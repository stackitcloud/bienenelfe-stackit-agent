"""Media boundaries and artifact access; no model weights/GPU needed."""

import importlib.util, json, os, sys, tempfile, time, unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services/media"))
TEMP = tempfile.TemporaryDirectory()
os.environ.update(
    MEDIA_DATA_DIR=TEMP.name,
    MEDIA_CONFIG=str(ROOT / "services/media/models.yaml"),
    SERVICE_TOKEN="test-internal",
    MEDIA_SIGNING_KEY="test-signing-secret",
    MEDIA_PUBLIC_BASE_URL="http://testserver",
)
spec = importlib.util.spec_from_file_location("media_app", ROOT / "services/media/app.py")
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)


class MediaTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app.app)
        self.auth = {"Authorization": "Bearer test-internal"}
        with app.db() as c:
            c.execute("DELETE FROM jobs")

    def create(self, **kw):
        with patch.object(
            app,
            "health",
            return_value={
                "status": "ok",
                "models": {
                    "image": True,
                    "video": True,
                    "analysis": True,
                    "video_image": True,
                    "speech": True,
                    "music": True,
                },
            },
        ):
            return self.client.post(
                "/jobs", json={"kind": "image", "prompt": "A small bird", **kw}, headers=self.auth
            )

    def test_auth(self):
        self.assertEqual(
            self.client.post("/jobs", json={"kind": "image", "prompt": "bird"}).status_code, 401
        )

    def test_plan_is_persisted_downloadable_and_scope_protected(self):
        from image_handoff import ImagePlan, digest

        plan = ImagePlan(
            operation="create",
            scope="complete",
            representation="diagram",
            description="One application",
            nodes=[{"id": "app", "label": "Application", "action": "add"}],
        )
        response = self.create(image_plan=plan.model_dump())
        self.assertEqual(response.status_code, 202)
        job = response.json()
        saved = self.client.get(job["plan_url"])
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["sha256"], digest(plan))
        self.assertEqual(saved.json()["plan"], plan.model_dump())
        self.assertEqual(self.client.get("/jobs/" + job["id"] + "/plan").status_code, 401)
        self.assertEqual(
            self.client.get("/jobs/" + job["id"] + "/plan", headers=self.auth).json(), saved.json()
        )
        self.assertIn(
            self.client.get(job["plan_url"].replace("key=", "key=wrong")).status_code, (403, 404)
        )
        self.assertEqual(
            self.client.post(
                "/plans/reference",
                json={"url": "https://example.test/other.png"},
                headers=self.auth,
            ).status_code,
            422,
        )
        self.assertEqual(self.create(kind="video", image_plan=plan.model_dump()).status_code, 422)
        edit = {**plan.model_dump(), "operation": "edit", "scope": "patch"}
        self.assertEqual(self.create(image_plan=edit).status_code, 422)

        from PIL import Image

        Image.new("RGB", (64, 48), "blue").save(app.DATA / job["id"] / "result.png")
        app.update(job["id"], "completed")
        self.assertEqual(
            self.client.post(
                "/plans/reference", json={"url": job["file_url"]}, headers=self.auth
            ).json()["plan"],
            saved.json(),
        )
        child = self.create(image_plan=edit, images=[job["file_url"]])
        self.assertEqual(child.status_code, 202)
        child_plan = self.client.get(child.json()["plan_url"]).json()
        reference = child_plan["references"][0]
        self.assertEqual(reference["job_id"], job["id"])
        self.assertEqual(reference["plan_sha256"], digest(plan))
        self.assertEqual(len(reference["input_sha256"]), 64)
        self.assertNotIn("key=", json.dumps(child_plan))

    def test_old_signed_image_origin_remains_editable_after_migration(self):
        from PIL import Image

        job = self.create().json()
        Image.new("RGB", (64, 64), "blue").save(app.DATA / job["id"] / "result.png")
        app.update(job["id"], "completed")
        with patch.object(app, "BASE", "https://new.example.com"):
            with patch.object(app, "LEGACY_BASE", "http://testserver"):
                self.assertEqual(self.create(images=[job["file_url"]]).status_code, 202)
                foreign = job["file_url"].replace(
                    "http://testserver", "https://foreign.example.com"
                )
                self.assertEqual(self.create(images=[foreign]).status_code, 422)
                forged = job["file_url"].replace("key=", "key=0")
                self.assertEqual(self.create(images=[forged]).status_code, 403)
            with patch.object(app, "LEGACY_BASE", ""):
                self.assertEqual(self.create(images=[job["file_url"]]).status_code, 422)

    def test_missing_gpu_is_unhealthy_and_rejects_jobs_without_queueing(self):
        with (
            patch.object(app, "gpu_available", return_value=False),
            patch.object(app, "artifacts_ready", return_value=True),
        ):
            self.assertEqual(self.client.get("/health").json()["status"], "gpu_unavailable")
            response = self.client.post(
                "/jobs", json={"kind": "image", "prompt": "A bird"}, headers=self.auth
            )
            self.assertEqual(response.status_code, 503)
            self.assertIn("GPU is unavailable", response.json()["detail"])
            with app.db() as c:
                self.assertEqual(c.execute("SELECT count(*) FROM jobs").fetchone()[0], 0)
        with (
            patch.object(app, "gpu_available", return_value=True),
            patch.object(app, "artifacts_ready", return_value=True),
        ):
            self.assertEqual(self.client.get("/health").json()["status"], "ok")

    def test_gpu_probe_handles_lost_devices_timeout_and_missing_tool(self):
        import gpu_health
        import subprocess
        from unittest.mock import Mock

        for result, expected in (
            (Mock(returncode=0, stdout="GPU-test\n"), True),
            (Mock(returncode=1, stdout=""), False),
            (Mock(returncode=0, stdout=""), False),
        ):
            with patch.object(gpu_health.subprocess, "run", return_value=result):
                self.assertEqual(gpu_health.gpu_available(), expected)
        for error in (FileNotFoundError(), subprocess.TimeoutExpired("nvidia-smi", 2)):
            with patch.object(gpu_health.subprocess, "run", side_effect=error):
                self.assertFalse(gpu_health.gpu_available())

    def test_strict_inputs(self):
        self.assertEqual(self.create(seconds=121).status_code, 422)
        self.assertEqual(self.create(model="external").status_code, 422)

    def test_video_duration_is_not_silently_shortened(self):
        self.assertEqual(self.create(kind="video", seconds=10).status_code, 422)
        with patch.dict(app.CONFIG["video"], {"max_seconds": 10}):
            for seconds in (1, 5, 10):
                result = self.create(kind="video", seconds=seconds)
                self.assertEqual(result.status_code, 202)
                saved = json.loads(app.row(result.json()["id"])["request"])
                self.assertEqual(saved["seconds"], seconds)
            self.assertEqual(self.create(kind="video", seconds=11).status_code, 422)

    def test_composition_is_bounded_and_requires_a_complete_scene_plan(self):
        settings = {"max_seconds": 60, "max_scenes": 8, "fade_seconds": 0.5}
        payload = dict(
            kind="video",
            sequence=True,
            scene_count=2,
            scenes=["A bird flies left", "A bird flies right"],
            seconds=12,
            transition="fade",
        )
        self.assertEqual(self.create(**payload).status_code, 503)
        with (
            patch.dict(app.CONFIG, {"video_sequence": settings}),
            patch.dict(app.CONFIG["video"], {"max_seconds": 10}),
        ):
            self.assertEqual(self.create(**payload).status_code, 202)
            self.assertEqual(self.create(**{**payload, "seconds": 61}).status_code, 422)
            self.assertEqual(self.create(**{**payload, "scene_count": 3}).status_code, 422)
            self.assertEqual(self.create(**{**payload, "seconds": 30}).status_code, 422)
            self.assertEqual(self.create(**{**payload, "kind": "image"}).status_code, 422)
            self.assertEqual(self.create(**{**payload, "sequence": False}).status_code, 422)

    def test_queue_bound(self):
        for i in range(3):
            self.assertEqual(self.create().status_code, 202)
        self.assertEqual(self.create().status_code, 429)

    def test_scoped_access_and_no_prompt(self):
        job = self.create().json()
        self.assertNotIn("prompt", json.dumps(job))
        self.assertEqual(self.client.get(job["status_url"]).status_code, 200)
        self.assertEqual(self.client.get(job["status_url"] + "x").status_code, 403)
        self.assertEqual(self.client.get("/jobs/" + job["id"]).status_code, 401)
        self.assertEqual(self.client.get("/media/jobs").status_code, 404)

    def test_expiry(self):
        job = self.create().json()
        with patch.object(app.time, "time", return_value=time.time() + 31 * 86400):
            self.assertEqual(self.client.get(job["view_url"]).status_code, 403)

    def test_pending_and_cancel(self):
        job = self.create().json()
        self.assertEqual(self.client.get(job["file_url"]).status_code, 409)
        self.assertIn("refresh", self.client.get(job["view_url"]).text)
        r = self.client.post("/jobs/" + job["id"] + "/cancel", headers=self.auth)
        self.assertEqual(r.json()["status"], "cancelled")
        self.assertNotIn("refresh", self.client.get(job["view_url"]).text)

    def test_video_download_and_range(self):
        job = self.create(kind="video").json()
        d = app.DATA / job["id"]
        (d / "result.mp4").write_bytes(bytes(range(100)))
        app.update(job["id"], "completed")
        r = self.client.get(job["file_url"], headers={"Range": "bytes=10-19"})
        self.assertEqual(r.status_code, 206)
        self.assertEqual(r.content, bytes(range(10, 20)))
        self.assertEqual(r.headers["content-type"], "video/mp4")
        self.assertIn(
            "attachment", self.client.get(job["download_url"]).headers["content-disposition"]
        )
        self.assertEqual(self.client.get(job["file_url"].replace(".mp4", ".png")).status_code, 404)

    def test_audio_validation_and_signed_playback(self):
        self.assertEqual(self.create(kind="speech").status_code, 422)
        self.assertEqual(self.create(kind="music").status_code, 422)
        self.assertEqual(self.create(kind="image", speech_text="Hello").status_code, 422)
        job = self.create(kind="speech", speech_text="Hello there").json()
        d = app.DATA / job["id"]
        (d / "result.wav").write_bytes(b"RIFF" + bytes(range(100)))
        app.update(job["id"], "completed")
        self.assertIn("<audio controls", self.client.get(job["view_url"]).text)
        response = self.client.get(job["file_url"], headers={"Range": "bytes=4-13"})
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.headers["content-type"], "audio/wav")
        self.assertEqual(self.client.get(job["file_url"].replace(".wav", ".mp4")).status_code, 404)
        self.assertEqual(self.client.get(job["file_url"] + "x").status_code, 403)
        music = self.create(kind="music", music_prompt="Warm acoustic guitar", seconds=120)
        self.assertEqual(music.status_code, 202)
        self.assertEqual(
            self.create(kind="music", music_prompt="Guitar", seconds=121).status_code, 422
        )

    def test_soundtrack_reference_is_local_signed_and_copied(self):
        original = self.create(kind="video").json()
        d = app.DATA / original["id"]
        (d / "result.mp4").write_bytes(b"private-video")
        (d / "result.json").write_text(
            json.dumps({"duration_seconds": 3, "width": 64, "height": 64})
        )
        app.update(original["id"], "completed")
        with (
            patch.object(app, "BASE", "https://new.example.com"),
            patch.object(app, "LEGACY_BASE", "http://testserver"),
        ):
            self.assertEqual(app.resolve_video(original["file_url"])[0], d / "result.mp4")
        job = self.create(
            kind="video", video_reference=original["file_url"], music_prompt="Quiet piano"
        ).json()
        target = app.DATA / job["id"]
        self.assertEqual((target / "silent.mp4").read_bytes(), b"private-video")
        request = (target / "request.json").read_text()
        self.assertNotIn("key=", request)
        self.assertTrue(json.loads(request)["video_reference"])
        for url in (
            original["file_url"] + "x",
            "https://example.com/film.mp4",
            original["file_url"].replace("testserver", "attacker.example"),
        ):
            self.assertIn(
                self.create(kind="video", video_reference=url, music_prompt="Piano").status_code,
                (403, 422),
            )
        self.assertEqual(
            self.create(kind="video", video_reference=original["file_url"]).status_code, 422
        )

    def image(self):
        import io, base64
        from PIL import Image

        data = io.BytesIO()
        Image.new("RGB", (64, 48), "red").save(data, format="PNG")
        return "data:image/png;base64," + base64.b64encode(data.getvalue()).decode()

    def test_private_inputs_and_analysis(self):
        image = self.image()
        job = self.create(kind="analysis", images=[image]).json()
        self.assertNotIn("file_url", job)
        saved = app.row(job["id"])["request"]
        self.assertNotIn("base64", saved)
        self.assertNotIn("images", saved)
        directory = app.DATA / job["id"]
        self.assertTrue((directory / "input-0.png").exists())
        self.assertNotIn(image, (directory / "request.json").read_text())
        (directory / "answer.txt").write_text("Private observation")
        app.update(job["id"], "completed")
        self.assertEqual(
            self.client.get("/jobs/" + job["id"], headers=self.auth).json()["answer"],
            "Private observation",
        )
        expires = int(job["created"]) + 30 * 86400
        for suffix in ("status", "view", "result.png", "input-0.png"):
            self.assertEqual(
                self.client.get(
                    f"/media/jobs/{job['id']}/{suffix}?expires={expires}&key={app.sign(job['id'], expires)}"
                ).status_code,
                404,
            )

    def test_input_validation_and_no_echo(self):
        for value in (
            "http://127.0.0.1/secrets",
            "http://[invalid",
            "file:///etc/passwd",
            "data:image/png;base64,AAAA",
            "data:image/svg+xml;base64,AAAA",
        ):
            result = self.create(images=[value])
            self.assertEqual(result.status_code, 422)
            self.assertNotIn(value, result.text)
        result = self.create(images=[self.image()] * 3)
        self.assertEqual(result.status_code, 422)
        self.assertNotIn("base64", result.text)
        self.assertEqual(self.create(kind="analysis").status_code, 422)
        self.assertEqual(self.create(kind="video", images=[self.image()] * 2).status_code, 422)

    def test_reuse_only_signed_local_output(self):
        job = self.create().json()
        directory = app.DATA / job["id"]
        from PIL import Image

        Image.new("RGB", (64, 64), "blue").save(directory / "result.png")
        app.update(job["id"], "completed")
        self.assertEqual(self.create(images=[job["file_url"]]).status_code, 202)
        self.assertEqual(self.create(images=[job["file_url"] + "x"]).status_code, 403)
        self.assertEqual(
            self.create(images=[job["file_url"].split("key=")[0] + "key=%C3%BC"]).status_code, 403
        )
        self.assertEqual(
            self.create(images=[job["file_url"].replace("testserver", "evil.example")]).status_code,
            422,
        )

    def test_pixel_limit(self):
        from unittest.mock import patch
        import image_inputs

        with patch.object(image_inputs, "MAX_PIXELS", 10):
            self.assertEqual(self.create(images=[self.image()]).status_code, 422)


if __name__ == "__main__":
    unittest.main(verbosity=2)
