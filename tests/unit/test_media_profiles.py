"""Media routing and geometry boundaries without model weights or GPU access."""

import sys
import unittest
import tempfile
import json
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services/media"))
from model_config import dimensions, model_kind, video_frames, artifacts_ready


class ProfileTests(unittest.TestCase):
    def test_adapter_download_is_part_of_readiness(self):
        base = {"model": "base", "revision": "one", "directory": "base"}
        adapter = {
            "model": "adapter",
            "revision": "two",
            "directory": "adapter",
            "high_noise": "high.safetensors",
            "low_noise": "low.safetensors",
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for item in (base, adapter):
                directory = root / item["directory"]
                directory.mkdir()
                (directory / "download-manifest.json").write_text(
                    json.dumps({key: item[key] for key in ("model", "revision")})
                )
            spec = {**base, "distillation": adapter}
            self.assertFalse(artifacts_ready(root, spec))
            for name in ("high.safetensors", "low.safetensors"):
                (root / "adapter" / name).touch()
            self.assertTrue(artifacts_ready(root, spec))
            (root / "adapter/download-manifest.json").write_text("{}")
            self.assertFalse(artifacts_ready(root, spec))

    def setUp(self):
        self.quality = yaml.safe_load((ROOT / "services/media/models.quality.yaml").read_text())
        self.shared = yaml.safe_load((ROOT / "services/media/models.yaml").read_text())

    def test_reference_routes_to_edit_model_only_when_configured(self):
        self.assertEqual(model_kind("image", True, self.quality), "image_edit")
        self.assertEqual(model_kind("image", False, self.quality), "image")
        self.assertEqual(model_kind("image", True, self.shared), "image")
        self.assertEqual(model_kind("video", True, self.quality), "video_image")
        self.assertEqual(model_kind("analysis", True, self.quality), "analysis")

    def test_extreme_reference_cannot_expand_pixel_budget(self):
        for key in ("image", "image_edit", "video", "video_image"):
            spec = self.quality[key]
            budget = spec["sizes"]["landscape"][0] * spec["sizes"]["landscape"][1]
            for reference in ((1, 20000), (20000, 1), (1024, 1024), (600, 800)):
                width, height = dimensions(spec, "source", reference)
                self.assertLessEqual(width * height, budget)
                self.assertGreaterEqual(min(width, height), 256)
                self.assertLessEqual(max(width, height), 1536)
                self.assertEqual(width % 32, 0)
                self.assertEqual(height % 32, 0)

    def test_shared_download_directory_requires_identical_weights(self):
        for config in (self.quality, self.shared):
            seen = {}
            for spec in config.values():
                if not isinstance(spec, dict) or "model" not in spec:
                    continue
                identity = spec["model"], spec["revision"]
                self.assertRegex(spec["revision"], r"^[0-9a-f]{40}$")
                self.assertEqual(seen.setdefault(spec["directory"], identity), identity)

    def test_group_photo_keeps_ratio_and_resolution(self):
        spec = self.quality["video_image"]
        for reference in ((2048, 1536), (1536, 2048), (1920, 1080), (1000, 1000)):
            width, height = dimensions(spec, "source", reference)
            self.assertLess(abs(width / height / (reference[0] / reference[1]) - 1), 0.02)
            self.assertGreaterEqual(width * height, 700000)

    def test_video_lengths_use_native_frames_without_loops_or_retiming(self):
        for seconds in range(1, 11):
            for fps in (16, 24):
                generated, exported = video_frames(seconds, fps)
                self.assertEqual((generated - 1) % 4, 0)
                self.assertGreaterEqual(generated, exported)
                self.assertLess(generated - exported, 4)
                self.assertEqual(exported / fps, seconds)


if __name__ == "__main__":
    unittest.main()
