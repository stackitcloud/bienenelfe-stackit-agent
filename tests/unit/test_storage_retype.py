"""Storage upgrades must never replace or detach a running server's boot volume."""

import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("retype", ROOT / "scripts/retype-volume.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class RetypeTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.current = {"performanceClass": "storage_premium_perf1", "status": "ATTACHED"}

    def request(self, method, path, payload=None):
        self.calls.append((method, path, payload))
        if method == "POST":
            self.current = {"performanceClass": payload["performanceClass"], "status": "ATTACHED"}
            return None
        return dict(self.current)

    def test_change_only_issues_retype(self):
        self.assertTrue(
            module.retype(
                self.request, "project", "eu01", "volume", "storage_premium_perf6", apply=True
            )
        )
        writes = [c for c in self.calls if c[0] != "GET"]
        self.assertEqual(
            writes,
            [
                (
                    "POST",
                    "/v2alpha1/projects/project/regions/eu01/volumes/volume/retype",
                    {"performanceClass": "storage_premium_perf6"},
                )
            ],
        )

    def test_check_does_not_mutate(self):
        with self.assertRaises(RuntimeError):
            module.retype(self.request, "project", "eu01", "volume", "storage_premium_perf6")
        self.assertTrue(all(c[0] == "GET" for c in self.calls))

    def test_already_configured_is_idempotent(self):
        self.current["performanceClass"] = "storage_premium_perf6"
        self.assertFalse(
            module.retype(
                self.request, "project", "eu01", "volume", "storage_premium_perf6", apply=True
            )
        )
        self.assertEqual(len(self.calls), 1)

    def test_busy_volume_is_not_retyped_again(self):
        self.current["status"] = "RETYPING"
        with self.assertRaises(RuntimeError):
            module.retype(
                self.request, "project", "eu01", "volume", "storage_premium_perf6", apply=True
            )
        self.assertTrue(all(c[0] == "GET" for c in self.calls))


if __name__ == "__main__":
    unittest.main()
