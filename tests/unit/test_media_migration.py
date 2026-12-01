"""Offline artifact migration preserves destination jobs and rejects unsafe merges."""

import importlib.util
import sqlite3
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("migration", ROOT / "scripts/merge-media-data.py")
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.source, self.destination = [
            Path(self.temp.name) / n for n in ("source", "destination")
        ]
        for path in (self.source, self.destination):
            path.mkdir()
            with sqlite3.connect(path / "jobs.db") as c:
                c.execute(
                    "CREATE TABLE jobs (id TEXT PRIMARY KEY, created REAL, updated REAL, status TEXT, request TEXT, error TEXT)"
                )

    def job(self, path, ident, status="completed"):
        with sqlite3.connect(path / "jobs.db") as c:
            c.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?)", (ident, 1, 2, status, "{}", None))
        if ".." not in ident:
            (path / ident).mkdir()
            (path / ident / "result.png").write_bytes(b"test image")

    def test_merge_retains_both_histories_and_is_repeatable(self):
        self.job(self.source, "a" * 32)
        self.job(self.destination, "b" * 32)
        self.assertEqual(migration.merge(self.source, self.destination), 1)
        self.assertEqual(migration.merge(self.source, self.destination), 0)
        with sqlite3.connect(self.destination / "jobs.db") as c:
            self.assertEqual(c.execute("SELECT count(*) FROM jobs").fetchone()[0], 2)
        self.assertEqual((self.destination / ("a" * 32) / "result.png").read_bytes(), b"test image")

    def test_active_queue_blocks_merge(self):
        self.job(self.source, "a" * 32, "running")
        with self.assertRaises(ValueError):
            migration.merge(self.source, self.destination)
        self.assertFalse((self.destination / ("a" * 32)).exists())

    def test_conflict_blocks_merge(self):
        self.job(self.source, "a" * 32)
        self.job(self.destination, "a" * 32, "failed")
        with self.assertRaises(ValueError):
            migration.merge(self.source, self.destination)

    def test_unsafe_identifier_blocks_merge(self):
        self.job(self.source, "../escape")
        with self.assertRaises(ValueError):
            migration.merge(self.source, self.destination)


if __name__ == "__main__":
    unittest.main()
