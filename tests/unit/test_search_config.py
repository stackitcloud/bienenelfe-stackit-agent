"""Relocation must preserve the live search key and keep templates secret-free."""

import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("search_config", ROOT / "deploy/search/configure.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class SearchConfigTests(unittest.TestCase):
    def test_existing_key_survives_migration_and_template_update(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "deploy/search").mkdir(parents=True)
            template = root / "deploy/search/settings.yml"
            template.write_text(
                "server:\n  secret_key: replace-at-deploy\nsearch:\n  default_lang: en\n"
            )
            key = "a" * 64
            (root / "searxng-settings.yml").write_text(f"server:\n  secret_key: {key}\n")
            module.render(root)
            target = root / ".secrets/search-settings.yml"
            self.assertIn(key, target.read_text())
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
            (root / "searxng-settings.yml").unlink()
            template.write_text(
                template.read_text().replace("default_lang: en", "default_lang: de")
            )
            module.render(root)
            self.assertIn(key, target.read_text())
            self.assertIn("default_lang: de", target.read_text())
            self.assertNotIn(key, template.read_text())

    def test_invalid_existing_key_is_not_silently_rotated(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "deploy/search").mkdir(parents=True)
            (root / "deploy/search/settings.yml").write_text("secret_key: replace-at-deploy")
            (root / "searxng-settings.yml").write_text("secret_key: unexpected")
            with self.assertRaises(ValueError):
                module.render(root)
            self.assertFalse((root / ".secrets/search-settings.yml").exists())


if __name__ == "__main__":
    unittest.main()
