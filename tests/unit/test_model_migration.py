"""Renaming model references must not rewrite user text or generated content."""

import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location(
    "migration", Path(__file__).resolve().parents[2] / "scripts/migrate-model-references.py"
)
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


class MigrationTests(unittest.TestCase):
    def test_only_model_selections_change(self):
        chat = {
            "models": ["Kolibri-1.1", "STACKIT-Assistent"],
            "title": "Kolibri-1.1",
            "messages": [{"model": "Kolibri-1.1", "content": "Kolibri-1.1"}],
            "history": {
                "messages": {"x": {"model": "kolibri-1.1", "content": {"model": "Kolibri-1.1"}}}
            },
        }
        result = migration.migrate_chat(chat)
        self.assertEqual(result["models"], ["Bienenelfe-1.1", "STACKIT-Assistent"])
        self.assertEqual(result["title"], "Kolibri-1.1")
        self.assertEqual(
            result["messages"][0], {"model": "Bienenelfe-1.1", "content": "Kolibri-1.1"}
        )
        self.assertEqual(result["history"]["messages"]["x"]["content"], {"model": "Kolibri-1.1"})
        self.assertEqual(migration.migrate_chat(result), result)


if __name__ == "__main__":
    unittest.main()
