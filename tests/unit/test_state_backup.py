#!/usr/bin/env python3
"""Remote snapshots must preserve active state and ignore stale local files."""

import json, pathlib, tempfile, unittest, os
from types import SimpleNamespace
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[2]
ns = {"__file__": str(ROOT / "scripts/project-secrets.py")}
exec(
    (ROOT / "scripts/project-secrets.py").read_text().split("parser = argparse.ArgumentParser")[0],
    ns,
)


class Missing(Exception):
    pass


class FakeS3:
    def __init__(self, data):
        self.objects = {
            k: data for k in ["kolibri/terraform.tfstate", "foundation/terraform.tfstate"]
        }
        self.writes = []
        self.corrupt = False

    def get_object(self, **kw):
        if kw["Key"] not in self.objects:
            raise Missing()
        data = self.objects[kw["Key"]]
        if self.corrupt and kw["Key"].startswith("snapshots/"):
            data = b"corrupt"
        return {"Body": SimpleNamespace(read=lambda: data), "VersionId": "source-version"}

    def put_object(self, **kw):
        assert kw["ServerSideEncryption"] == "AES256"
        assert kw["Metadata"]["source-version"] == "source-version"
        self.objects[kw["Key"]] = kw["Body"]
        self.writes.append(kw["Key"])
        return {"VersionId": str(len(self.writes))}


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        self.state = {"lineage": "project-lineage", "serial": 7, "resources": [{"type": "test"}]}
        self.data = json.dumps(self.state).encode()
        self.client = FakeS3(self.data)
        ns.update(
            ROOT=self.root,
            cfg={"state_bucket": "private-test", "project_id": "example-project"},
            s3=lambda: self.client,
        )

    def test_relocated_files_keep_existing_vault_keys(self):
        self.assertEqual(
            ns["secret_file_key"]("infra/compute/environment.auto.tfvars.json"),
            "environment.auto.tfvars.json",
        )
        self.assertEqual(
            ns["secret_file_key"](".secrets/search-settings.yml"), "searxng-settings.yml"
        )
        self.assertEqual(ns["secret_file_key"](".secrets/media.env"), "media.env")

    def test_optional_secret_restore_skips_only_missing_values(self):
        import requests
        from unittest.mock import Mock

        for status in (404, 403):
            response = requests.Response()
            response.status_code = status
            getter = Mock(side_effect=requests.HTTPError(response=response))
            with patch.dict(ns, LOCAL_FILES=[], get=getter):
                if status == 404:
                    ns["restore_operator_files"]()
                else:
                    with self.assertRaises(requests.HTTPError):
                        ns["restore_operator_files"]()
        self.assertFalse((self.root / ".local/huggingface.token").exists())

    def test_optional_secret_restore_is_private_and_never_overwrites(self):
        import base64
        from unittest.mock import Mock

        getter = Mock(return_value={"content_b64": base64.b64encode(b"test-only").decode()})
        with patch.dict(ns, LOCAL_FILES=[], get=getter):
            ns["restore_operator_files"]()
            target = self.root / ".local/huggingface.token"
            self.assertEqual(target.read_bytes(), b"test-only")
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
            target.write_bytes(b"operator-updated")
            ns["restore_operator_files"]()
            self.assertEqual(target.read_bytes(), b"operator-updated")
            self.assertEqual(getter.call_count, 1)

    def test_snapshots_preserve_active_objects(self):
        ns["backup_states"]()
        self.assertEqual(len(self.client.writes), 2)
        for key in self.client.writes:
            self.assertTrue(key.startswith("snapshots/"))
            self.assertEqual(self.client.objects[key], self.data)
        self.assertEqual(self.client.objects["kolibri/terraform.tfstate"], self.data)

    def test_ignores_stale_local_state(self):
        (self.root / "terraform.tfstate").write_text('{"serial":99,"lineage":"unrelated"}')
        ns["backup_states"]()
        for key in self.client.writes:
            self.assertEqual(self.client.objects[key], self.data)

    def test_repeated_snapshots_use_distinct_paths(self):
        ns["backup_states"]()
        ns["backup_states"]()
        self.assertEqual(len(set(self.client.writes)), 4)

    def test_missing_remote_state_fails(self):
        self.client.objects.clear()
        with self.assertRaises(Missing):
            ns["backup_states"]()
        self.assertFalse(self.client.writes)

    def test_detects_corrupt_snapshot(self):
        self.client.corrupt = True
        with self.assertRaises(RuntimeError):
            ns["backup_states"]()

    def test_backend_credentials_do_not_inherit_aws_session(self):
        with (
            patch.dict(
                os.environ,
                {"AWS_SESSION_TOKEN": "unrelated", "AWS_SECURITY_TOKEN": "unrelated"},
                clear=True,
            ),
            patch.dict(
                ns, {"get": lambda p: {"accessKey": "example", "secretAccessKey": "example"}}
            ),
        ):
            env = ns["backend_environment"]()
            self.assertNotIn("AWS_SESSION_TOKEN", env)
            self.assertNotIn("AWS_SECURITY_TOKEN", env)
            self.assertEqual(env["TF_VAR_project_id"], "example-project")


if __name__ == "__main__":
    unittest.main()
