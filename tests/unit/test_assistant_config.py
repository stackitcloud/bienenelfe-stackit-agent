"""Meaningful file-driven configuration tests, without a model or cloud calls."""

import asyncio, json, shutil, sys, tempfile, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services/knowledge"))
import yaml
import runtime_config as c

SOURCE = Path(__file__).resolve().parents[2] / "assistant"


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "config"
        shutil.copytree(SOURCE, self.root)

    def edit(self, file, change):
        p = self.root / file
        data = yaml.safe_load(p.read_text())
        change(data)
        p.write_text(yaml.safe_dump(data, sort_keys=False))

    def load(self):
        return c.load_bundle(self.root)

    def test_default_profiles_and_sources(self):
        s = self.load()
        self.assertEqual(set(s.profiles), {"STACKIT-Assistent", "Bienenelfe-1.1"})
        self.assertEqual(len(s.sources()), 10)
        self.assertEqual(s.sources("Bienenelfe-1.1"), {})

    def test_legacy_model_aliases_resolve_without_duplicate_profiles(self):
        snapshot = self.load()
        for model in ("Bienenelfe-1.1", "bienenelfe-1.1", "Kolibri-1.1", "kolibri-1.1"):
            self.assertEqual(snapshot.resolve_profile(model).id, "Bienenelfe-1.1")
        self.assertIsNone(snapshot.resolve_profile("missing"))
        self.assertIsNone(snapshot.resolve_profile(None))
        self.assertIsNone(snapshot.resolve_profile([]))
        self.assertNotIn("Kolibri-1.1", snapshot.profiles)

    def test_alias_collision_is_rejected(self):
        self.edit("profiles/bienenelfe.yaml", lambda p: p.update(aliases=["STACKIT-Assistent"]))
        with self.assertRaisesRegex(ValueError, "Duplicate profile alias"):
            self.load()

    def test_disabled_profile_does_not_leave_aliases_active(self):
        self.edit("profiles/bienenelfe.yaml", lambda p: p.update(enabled=False))
        self.assertIsNone(self.load().resolve_profile("Kolibri-1.1"))

    def test_instruction_plugin_is_discovered_without_code(self):
        self.edit("plugins/explain-terms/plugin.yaml", lambda p: p.update(enabled=True))
        s = self.load()
        self.assertIn("explain-terms", s.active_plugins())
        self.assertIn("abbreviations", s.plugin_texts["explain-terms"])

    def test_web_plugin_disabled(self):
        self.edit("plugins/web-research/plugin.yaml", lambda p: p.update(enabled=False))
        self.assertIsNone(self.load().capability("web_research"))

    def test_source_disabled_even_while_index_exists(self):
        self.edit("plugins/stackit-framework/plugin.yaml", lambda p: p.update(enabled=False))
        self.assertNotIn("framework", self.load().sources())

    def test_individual_repository_disabled(self):
        self.edit(
            "plugins/stackit-repositories/plugin.yaml",
            lambda p: next(s for s in p["sources"] if s["id"] == "cli").update(enabled=False),
        )
        self.assertNotIn("cli", self.load().sources())

    def test_dependency_cannot_silently_disappear(self):
        self.edit("plugins/stackit-repositories/plugin.yaml", lambda p: p.update(enabled=False))
        with self.assertRaisesRegex(ValueError, "dependency"):
            self.load()

    def test_new_profile_uses_existing_backend(self):
        data = yaml.safe_load((self.root / "profiles/stackit.yaml").read_text())
        data.update(id="STACKIT-Demo", name="Demo", plugins=["stackit-docs"])
        (self.root / "profiles/demo.yaml").write_text(yaml.safe_dump(data))
        s = self.load()
        self.assertIn("STACKIT-Demo", s.profiles)
        self.assertEqual(set(s.sources("STACKIT-Demo")), {"docs"})
        self.assertEqual(s.settings.backend_model, "bienenelfe-1.1")

    def test_new_public_url_plugin(self):
        p = self.root / "plugins/example/plugin.yaml"
        p.parent.mkdir()
        p.write_text(
            yaml.safe_dump(
                {
                    "id": "example",
                    "kind": "knowledge",
                    "sources": [
                        {
                            "id": "extra-doc",
                            "kind": "urls",
                            "urls": ["https://framework.stackit.cloud/"],
                        }
                    ],
                }
            )
        )
        self.assertIn("extra-doc", self.load().sources())

    def test_invalid_prompt_placeholder_is_rejected(self):
        (self.root / "prompts/answer.md").write_text("Hello {{assistant_title}}")
        with self.assertRaisesRegex(ValueError, "placeholder"):
            self.load()

    def test_duplicate_keys_rejected(self):
        p = self.root / "assistant.yaml"
        p.write_text(p.read_text() + "\nschema_version: 1\n")
        with self.assertRaisesRegex(ValueError, "Duplicate YAML key"):
            self.load()

    def test_executable_yaml_is_not_a_plugin(self):
        (self.root / "assistant.yaml").write_text('!!python/object/apply:os.system ["false"]')
        with self.assertRaises(yaml.constructor.ConstructorError):
            self.load()

    def test_unknown_options_are_errors(self):
        self.edit("assistant.yaml", lambda p: p["limits"].update(reseach_calls=100))
        with self.assertRaises(ValueError):
            self.load()

    def test_limits_have_real_upper_bounds(self):
        self.edit("assistant.yaml", lambda p: p["limits"].update(generation_calls=130))
        with self.assertRaises(ValueError):
            self.load()

    def test_prompt_cannot_escape_bundle(self):
        self.edit("assistant.yaml", lambda p: p["prompts"].update(answer="../outside.md"))
        with self.assertRaisesRegex(ValueError, "Missing prompt"):
            self.load()

    def test_invalid_edit_retains_last_valid_snapshot(self):
        r = c.Registry(self.root)
        old = r.current()
        self.edit("assistant.yaml", lambda p: p["limits"].update(queries=999))
        self.assertEqual(r.current().version, old.version)
        self.assertIsNotNone(r.error)
        self.edit("assistant.yaml", lambda p: p["limits"].update(queries=1))
        self.assertNotEqual(r.current().version, old.version)
        self.assertIsNone(r.error)

    def test_snapshot_stays_stable_during_a_request(self):
        old = self.load()
        self.edit("plugins/web-research/plugin.yaml", lambda p: p.update(enabled=False))
        new = self.load()
        with c.bind(old, "STACKIT-Assistent"):
            self.assertIsNotNone(c.capability("web_research"))
            with c.bind(new, "STACKIT-Assistent"):
                self.assertIsNone(c.capability("web_research"))
            self.assertIsNotNone(c.capability("web_research"))

    def test_github_path_exclusions(self):
        s = c.Source(
            id="git-test",
            kind="git",
            url="https://github.com/stackitcloud/stackit-cli",
            exclude_paths=["/testdata/"],
        )
        self.assertFalse(
            s.accepts("https://github.com/stackitcloud/stackit-cli/blob/abc/testdata/a.tf")
        )
        self.assertTrue(s.accepts("https://github.com/stackitcloud/stackit-cli/blob/abc/README.md"))

    def test_sources_do_not_reuse_another_host(self):
        s = c.Source(id="docs", kind="sitemap", url="https://docs.stackit.cloud")
        self.assertFalse(s.accepts("https://example.org/old-document"))

    def test_unsafe_git_ref_rejected(self):
        with self.assertRaises(ValueError):
            c.Source(
                id="git-test",
                kind="git",
                url="https://github.com/stackitcloud/stackit-cli",
                ref="--upload-pack=false",
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
