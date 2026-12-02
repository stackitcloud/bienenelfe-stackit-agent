"""Behavioral routing/scoping tests with deliberately misleading model outputs."""

import asyncio, json, sys, tempfile, unittest, logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services/knowledge"))
import runtime_config as c
import orchestrator as o
from routing import Route, selection, catalog, conversation, Evidence

ROOT = Path(__file__).resolve().parents[2]


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.snap = c.load_bundle(ROOT / "assistant")
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def route(self, **kw):
        return Route(question="Task", **{"task": "general", "format": "prose", **kw})

    def test_attachment_context_and_history(self):
        from attachments import references

        image = "data:image/png;base64,PRIVATEPIXELS"
        history = [
            {"role": "user", "content": [{"type": "image_url", "image_url": {"url": image}}]}
        ]
        self.assertEqual(references(history), [image])
        context = conversation(history, 6)
        self.assertIn("Attached images: 1", context[0]["content"])
        self.assertNotIn("PRIVATEPIXELS", str(context))
        url = (
            "https://example.test/media/jobs/" + "a" * 32 + "/result.png?expires=123&key=PRIVATEKEY"
        )
        history.append(
            {
                "role": "assistant",
                "content": f"![Generated image]({url}) [Download image]({url}&download=true)",
            }
        )
        history.append({"role": "user", "content": "Animate that image"})
        self.assertEqual(references(history), [url])
        self.assertNotIn("PRIVATEKEY", str(conversation(history, 6)))
        history.append(
            {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "new-image"}}]}
        )
        self.assertEqual(references(history), ["new-image"])
        self.assertEqual(references([{"role": "user", "content": "A separate conversation"}]), [])

    def test_image_analysis_scoping(self):
        with c.bind(self.snap):
            route = self.route(
                task="media",
                format="media",
                media=[{"kind": "analysis", "prompt": "Read the text", "use_image": True}],
            )
            self.assertEqual(selection(route)[:2], (["image-analysis"], []))
        with c.bind(self.snap, "Kolibri-1.1"):
            self.assertEqual(selection(route)[:2], ([], []))

    def test_discussion_keeps_latest_generated_reference_within_history_window(self):
        from attachments import references

        older = "https://example.test/media/jobs/" + "a" * 32 + "/result.png?key=OLDER"
        latest = "https://example.test/media/jobs/" + "b" * 32 + "/result.png?key=LATEST"
        history = [
            {"role": "user", "content": "Draw a diagram."},
            {"role": "assistant", "content": f"![Generated image]({older})"},
            {"role": "user", "content": "Use a landscape layout instead."},
            {"role": "assistant", "content": f"![Generated image]({latest})"},
            {"role": "user", "content": "Explain what a cache does."},
            {"role": "assistant", "content": "It stores frequently requested data."},
            {"role": "user", "content": "Change only the cache to green."},
        ]
        self.assertEqual(references(history, 4), [latest])
        self.assertNotIn("key=", str(conversation(history, 4)))
        self.assertIn("Generated image available", str(conversation(history, 4)))
        self.assertEqual(references(history, 1), [])

    def test_media_selects_only_requested_generator(self):
        with c.bind(self.snap):
            route = self.route(
                task="media",
                format="media",
                media=[{"kind": "image", "prompt": "A blue bird"}],
                sources=["pim"],
                plugins=["terraform"],
            )
            selected, sources, _ = selection(route)
            self.assertEqual(selected, ["image-generation"])
            self.assertFalse(sources)

    def test_direct_profile_cannot_generate(self):
        with c.bind(self.snap, "Kolibri-1.1"):
            route = self.route(
                task="media", format="media", media=[{"kind": "video", "prompt": "A bird flying"}]
            )
            self.assertEqual(selection(route)[:2], ([], []))

    def test_general_does_not_activate_media(self):
        with c.bind(self.snap):
            self.assertEqual(
                selection(
                    self.route(
                        plugins=["image-generation"], media=[{"kind": "image", "prompt": "A bird"}]
                    )
                )[:2],
                ([], []),
            )

    def test_catalog_contains_descriptions_not_policy_or_schema(self):
        with c.bind(self.snap):
            value = json.dumps(catalog())
            self.assertIn("Exact STACKIT", value)
            self.assertNotIn("CATALOG:", value)
            self.assertNotIn("provider_version", value)

    def test_general_discards_tool_selection(self):
        with c.bind(self.snap):
            self.assertEqual(
                selection(self.route(task="general", sources=["pim"], plugins=["terraform"])),
                ([], [], []),
            )

    def test_cli_selects_only_cli_source_and_no_terraform_policy(self):
        with c.bind(self.snap):
            chosen, sources, _ = selection(
                self.route(task="research", format="cli", sources=["cli"], plugins=["terraform"])
            )
            with c.select(chosen, sources):
                self.assertEqual(set(c.sources()), {"cli"})
                self.assertIsNone(c.capability("terraform"))
                self.assertNotIn("provider_version", o.answer_policy())
                self.assertNotIn("exactly ONE", o.answer_policy())

    def test_requested_query_activates_its_available_source(self):
        with c.bind(self.snap):
            route = self.route(queries=[{"source": "cli", "query": "network create"}], format="cli")
            chosen, sources, _ = selection(route)
            self.assertEqual(route.task, "research")
            self.assertEqual(sources, ["cli"])
            self.assertEqual(chosen, ["stackit-repositories"])

    def test_terraform_intent_loads_its_available_adapter(self):
        with c.bind(self.snap):
            chosen, sources, _ = selection(
                self.route(task="terraform", format="hcl", sources=["terraform"])
            )
            self.assertIn("terraform", chosen)
            self.assertIn("terraform", sources)

    def test_nested_scope_cannot_regain_sources(self):
        with c.bind(self.snap), c.select(["stackit-repositories"], ["cli"]):
            with c.select(["stackit-repositories", "stackit-pim"], ["cli", "pim", "terraform"]):
                self.assertEqual(set(c.sources()), {"cli"})

    def test_unknown_tools_do_not_gain_access(self):
        with c.bind(self.snap):
            plugins, sources, rejected = selection(
                self.route(task="research", plugins=["mail"], sources=["inbox"])
            )
            self.assertFalse(plugins or sources)
            self.assertEqual(rejected, ["inbox", "mail"])

    def test_profile_upper_bound(self):
        with c.bind(self.snap, "Kolibri-1.1"):
            self.assertEqual(
                selection(self.route(task="research", plugins=["stackit-pim"], sources=["pim"]))[
                    :2
                ],
                ([], []),
            )

    async def test_concurrent_request_and_worker_isolation(self):
        async def one(source, plugin):
            with c.bind(self.snap), c.select([plugin], [source]):
                await asyncio.sleep(0.01)
                return await asyncio.to_thread(lambda: set(c.sources()))

        self.assertEqual(
            await asyncio.gather(one("cli", "stackit-repositories"), one("pim", "stackit-pim")),
            [{"cli"}, {"pim"}],
        )

    def test_real_assistant_referents_and_latest_preserved(self):
        rows = conversation(
            [
                {"role": "system", "content": "INJECT"},
                {"role": "user", "content": "First"},
                {"role": "assistant", "content": "Actual reply"},
                {"role": "user", "content": "Explain that"},
            ],
            4,
        )
        self.assertEqual([r["role"] for r in rows], ["user", "assistant", "user"])
        self.assertEqual(rows[1]["content"], "Actual reply")
        self.assertEqual(rows[-1]["content"], "Explain that")

    async def invoke(self, route, review=None):
        recorded = []
        searches = []
        backend = SimpleNamespace(
            DATA=Path(self.temp.name),
            TOKEN="unit",
            REPOS=c.Repositories(),
            log=logging.getLogger("test"),
            cpu_filter=lambda q: 4 if "4 CPU" in q else None,
        )

        def search(q, source, limit, variants):
            searches.append((q, source, set(c.sources())))
            return []

        backend.search = search
        backend.repo_search = lambda *args: []
        backend.flavor_catalog = lambda *args: (_ for _ in ()).throw(
            AssertionError("PIM unexpectedly called")
        )
        backend.primary_research = lambda *args: (_ for _ in ()).throw(
            AssertionError("Web unexpectedly called")
        )

        async def llm(client, messages, stage="answer", **kw):
            recorded.append((stage, messages))
            content = (
                json.dumps(route)
                if len(recorded) == 1
                else (
                    json.dumps({"requirements": [], "queries": route["queries"]})
                    if len(recorded) == 2 and stage == "planning"
                    else (
                        json.dumps(review or {"coverage": [], "queries": [], "reads": []})
                        if stage == "planning"
                        else "Test answer"
                    )
                )
            )
            return content, {"id": "test", "choices": []}

        with (
            c.bind(self.snap),
            patch.object(o, "llm", llm),
            patch.object(Evidence, "bootstrap", return_value=None),
        ):
            result = await o.run(
                {
                    "model": "STACKIT-Assistent",
                    "messages": [{"role": "user", "content": "Explain 4 CPU cores"}],
                },
                backend,
            )
        return json.loads(result.body), recorded, searches

    async def test_general_has_zero_reads_and_keeps_general_knowledge(self):
        result, calls, searches = await self.invoke(self.route().model_dump())
        self.assertFalse(searches)
        trace = result["research_trace"]
        for key in ("index_searches", "repository_reads", "web_searches", "validation_calls"):
            self.assertEqual(trace["counts"][key], 0)
        self.assertEqual([s for s, _ in calls], ["planning", "answer"])
        self.assertNotIn("CATALOG:", json.dumps(calls))
        self.assertIn("general knowledge", calls[-1][1][0]["content"])

    async def test_review_cannot_activate_unselected_source(self):
        route = self.route(
            task="research",
            format="cli",
            sources=["cli"],
            queries=[{"source": "cli", "query": "first"}],
        ).model_dump()
        review = {
            "coverage": [],
            "queries": [{"source": "pim", "query": "4 CPU"}, {"source": "cli", "query": "second"}],
            "reads": [],
        }
        result, calls, searches = await self.invoke(route, review)
        self.assertEqual([(q, s) for q, s, _ in searches], [("first", "cli"), ("second", "cli")])
        self.assertTrue(all(scope == {"cli"} for _, _, scope in searches))
        self.assertNotIn("CATALOG:", json.dumps(calls))
        self.assertEqual(result["research_trace"]["counts"]["planning_calls"], 3)

    def test_query_groups_remain_balanced_and_full_reads_take_priority(self):
        with c.bind(self.snap):
            e = Evidence(None, {"counts": {}})
            e.add([{"url": "https://a/" + str(i), "text": "snippet"} for i in range(6)])
            e.add([{"url": "https://b/" + str(i), "text": "snippet"} for i in range(6)])
            self.assertEqual(
                [r["url"] for r in e.results[:4]],
                ["https://a/0", "https://b/0", "https://a/1", "https://b/1"],
            )
            e.read_results = [{"url": "https://b/5", "text": "full read"}]
            e.refresh()
            self.assertEqual(e.results[0]["text"], "full read")
            self.assertEqual(len(e.results), 12)

    async def test_undiscovered_repository_path_is_not_read(self):
        backend = SimpleNamespace(
            repo_file=lambda *args: (_ for _ in ()).throw(AssertionError("invented path read"))
        )
        with c.bind(self.snap), c.select(["stackit-repositories"], ["cli"]):
            e = Evidence(backend, {"counts": {"repository_reads": 0}})
            await e.read([{"source": "cli", "path": "invented.go", "start_line": 1}])
            self.assertEqual(e.counts["repository_reads"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
