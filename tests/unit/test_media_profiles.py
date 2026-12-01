"""Media routing and geometry boundaries without model weights or GPU access."""

import sys
import unittest
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "services/media"))
from model_config import dimensions, model_kind


class ProfileTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
