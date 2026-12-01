import subprocess, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services/knowledge"))
from repository_search import discover


class RepositorySearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)

    def write(self, path, content):
        p = self.root / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)

    def add(self):
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True)

    def test_late_path_is_ranked_before_result_cap(self):
        for i in range(650):
            self.write("docs/a" + str(i) + ".md", "generic compute example\n")
        self.write("docs/z_compute_allocate.md", "compute allocate precise syntax\n")
        self.add()
        self.assertEqual(
            discover(self.root, "compute allocate", lambda p: True)[0]["path"],
            "docs/z_compute_allocate.md",
        )

    def test_contiguous_command_beats_different_nested_command(self):
        self.write("docs/tool_server_create.md", "tool server create\n")
        self.write(
            "docs/tool_server_command_create.md",
            "tool server command create\nhelp flags available\n",
        )
        self.write("docs/tool_other.md", "other\n")
        self.add()
        self.assertEqual(
            discover(self.root, "server create", lambda p: True)[0]["path"],
            "docs/tool_server_create.md",
        )

    def test_extra_search_word_does_not_hide_exact_command(self):
        self.write("docs/tool_server_create.md", "tool server create\n")
        self.write("docs/tool_server_backup_create.md", "tool server backup create\nhelp flags\n")
        self.write("docs/tool_other.md", "other\n")
        self.add()
        self.assertEqual(
            discover(self.root, "tool server create --help", lambda p: True)[0]["path"],
            "docs/tool_server_create.md",
        )

    def test_excluded_path_is_never_discovered(self):
        self.write("private/target.md", "unique target\n")
        self.write("docs/other.md", "other information\n")
        self.add()
        self.assertFalse(
            any(
                r["path"].startswith("private/")
                for r in discover(
                    self.root, "unique target", lambda p: not p.startswith("private/")
                )
            )
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
