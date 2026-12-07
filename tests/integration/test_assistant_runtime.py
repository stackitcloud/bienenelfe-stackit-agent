"""Run in a disposable knowledge container with a synthetic database. No real model calls."""

import asyncio, json, os, shutil, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, "/app")
import httpx, yaml
from fastapi.testclient import TestClient
import app, orchestrator, runtime_config as c


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "config"
        shutil.copytree("/config", self.root)
        self.original = c.registry
        c.registry = c.Registry(self.root)
        self.addCleanup(setattr, c, "registry", self.original)
        self.client = TestClient(app.app)
        self.headers = {"Authorization": "Bearer " + os.environ["SERVICE_TOKEN"]}

    def edit(self, file, change):
        p = self.root / file
        d = yaml.safe_load(p.read_text())
        change(d)
        p.write_text(yaml.safe_dump(d, sort_keys=False))

    def reload(self):
        return self.client.post("/assistant/config/reload", headers=self.headers)

    def get(self, path, **kw):
        return self.client.get(path, headers=self.headers, **kw)

    def ask(self, model="STACKIT-Assistent"):
        return self.client.post(
            "/v1/chat/completions",
            headers=self.headers,
            json={
                "model": model,
                "stream": False,
                "messages": [{"role": "user", "content": "Test request"}],
            },
        )

    def test_disabled_source_cannot_return_cached_documents(self):
        app.put(
            "framework",
            "https://framework.stackit.cloud/test-fixture",
            "Hystax fixture",
            "Hystax synthetic migration test fixture",
        )
        self.assertTrue(self.get("/search", params={"q": "Hystax", "source": "framework"}).json())
        self.edit("plugins/stackit-framework/plugin.yaml", lambda p: p.update(enabled=False))
        self.assertEqual(self.reload().status_code, 200)
        self.assertEqual(
            self.get("/search", params={"q": "Hystax", "source": "framework"}).json(), []
        )
        with patch.object(app, "search_variants", lambda q: (q,)):
            result = self.get("/search", params={"q": "Hystax"}).json()
        self.assertFalse(any(x["source"] == "framework" for x in result))

    def test_disabled_pim_rejects_catalog_access(self):
        self.edit("plugins/stackit-pim/plugin.yaml", lambda p: p.update(enabled=False))
        self.reload()
        self.assertEqual(self.get("/pim/flavors", params={"vcpus": 4}).status_code, 403)
        self.assertEqual(self.get("/pim/skus").status_code, 403)

    def test_disabled_web_does_not_call_search(self):
        self.edit("plugins/web-research/plugin.yaml", lambda p: p.update(enabled=False))
        self.reload()
        with patch.object(app, "websearch", side_effect=AssertionError("Disabled search executed")):
            self.assertEqual(self.get("/web/search", params={"q": "STACKIT"}).status_code, 403)
            self.assertEqual(
                self.get("/fetch", params={"url": "https://stackit.com"}).status_code, 403
            )

    def test_invalid_reload_keeps_last_valid_config(self):
        version = self.get("/assistant/config").json()["version"]
        self.edit("assistant.yaml", lambda d: d["limits"].update(queries=130))
        self.assertEqual(self.reload().status_code, 422)
        status = self.get("/assistant/config").json()
        self.assertEqual(status["version"], version)
        self.assertTrue(status["last_reload_error"])

    def test_added_profile_has_its_own_plugin_scope(self):
        d = yaml.safe_load((self.root / "profiles/stackit.yaml").read_text())
        d.update(id="STACKIT-Demo", name="Demo", plugins=["stackit-docs"])
        (self.root / "profiles/demo.yaml").write_text(yaml.safe_dump(d))
        self.reload()
        self.assertIn("STACKIT-Demo", [m["id"] for m in self.get("/v1/models").json()["data"]])

        async def llm(client, messages, stage="answer", **kw):
            content = (
                json.dumps(
                    {
                        "question": "Test",
                        "task": "research",
                        "format": "prose",
                        "sources": ["docs"],
                        "queries": [
                            {"source": "docs", "query": "one"},
                            {"source": "docs", "query": "two"},
                        ],
                    }
                )
                if stage == "planning"
                else "Demo response"
            )
            return content, {
                "id": "test",
                "object": "chat.completion",
                "created": 1,
                "model": "bienenelfe-1.1",
                "choices": [],
            }

        scopes = []

        def search(*a, **kw):
            scopes.append(set(c.sources()))
            return []

        with patch.object(orchestrator, "llm", llm), patch.object(app, "search", search):
            result = self.ask("STACKIT-Demo").json()
        self.assertEqual(result["model"], "STACKIT-Demo")
        self.assertTrue(scopes)
        self.assertTrue(all(s == {"docs"} for s in scopes))

    def test_disabled_terraform_cannot_invoke_validation(self):
        self.edit("plugins/terraform/plugin.yaml", lambda p: p.update(enabled=False))
        self.reload()
        calls = []

        async def llm(client, messages, **kw):
            calls.append(kw.get("stage"))
            return json.dumps(
                {
                    "question": "Terraform example",
                    "task": "terraform",
                    "format": "hcl",
                    "plugins": ["terraform"],
                }
            ), {}

        with patch.object(orchestrator, "llm", llm):
            result = self.ask().json()
        self.assertEqual(calls, ["planning"])
        self.assertIn("disabled", result["choices"][0]["message"]["content"])

    def test_configured_query_limit_is_executed(self):
        self.edit("assistant.yaml", lambda d: d["limits"].update(queries=1, evidence_review=False))
        self.reload()
        calls = []

        async def llm(client, messages, stage="answer", **kw):
            content = (
                json.dumps(
                    {
                        "question": "Test",
                        "task": "research",
                        "format": "prose",
                        "sources": ["docs"],
                        "queries": [
                            {"source": "docs", "query": q} for q in ["first", "second", "third"]
                        ],
                    }
                )
                if stage == "planning"
                else "OK"
            )
            return content, {"id": "test", "created": 1, "model": "bienenelfe-1.1", "choices": []}

        def search(*args, **kw):
            calls.append(args[0])
            return []

        with patch.object(orchestrator, "llm", llm), patch.object(app, "search", search):
            result = self.ask().json()
        self.assertEqual(calls, ["first"])
        self.assertEqual(result["research_trace"]["counts"]["index_searches"], 1)

    def test_profile_parameters_reach_the_same_base_model(self):
        self.edit(
            "profiles/stackit.yaml",
            lambda p: p["parameters"].update(temperature=0.25, max_tokens=1000),
        )
        snap = c.registry.current()
        captured = []

        class Client:
            async def post(self, url, json):
                captured.append(json)
                return httpx.Response(
                    200,
                    request=httpx.Request("POST", url),
                    json={"choices": [{"message": {"content": "OK"}}]},
                )

        async def fit(*args):
            return 1

        async def invoke():
            with c.bind(snap, "STACKIT-Assistent"), patch.object(orchestrator, "fit_context", fit):
                await orchestrator.llm(Client(), [{"role": "user", "content": "Test"}])

        asyncio.run(invoke())
        self.assertEqual(captured[0]["model"], "bienenelfe-1.1")
        self.assertEqual(captured[0]["temperature"], 0.25)
        self.assertEqual(captured[0]["max_tokens"], 1000)

    def test_duplicate_public_url_keeps_original_source(self):
        url = "https://framework.stackit.cloud/de/migration/assetcontainer/hystax/hystax-acura-live-migration/"
        with app.db() as db:
            before = db.execute(
                "SELECT count(*) FROM documents WHERE source=? AND url=?", ("framework", url)
            ).fetchone()[0]
        self.assertTrue(before)
        plugin = self.root / "plugins/extra-public/plugin.yaml"
        plugin.parent.mkdir()
        plugin.write_text(
            yaml.safe_dump(
                {
                    "id": "extra-public",
                    "kind": "knowledge",
                    "sources": [{"id": "extra-public", "kind": "urls", "urls": [url]}],
                }
            )
        )
        self.reload()
        snap = c.registry.current()
        app.sync_source(snap, snap.sources()["extra-public"])
        with app.db() as db:
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM documents WHERE source=? AND url=?", ("framework", url)
                ).fetchone()[0],
                before,
            )
            self.assertEqual(
                db.execute(
                    "SELECT count(*) FROM documents WHERE source=? AND url=?", ("extra-public", url)
                ).fetchone()[0],
                1,
            )
        result = self.get("/search", params={"q": "Hystax", "source": "extra-public"}).json()
        self.assertTrue(result)
        self.edit("plugins/extra-public/plugin.yaml", lambda p: p.update(enabled=False))
        self.reload()
        self.assertEqual(
            self.get("/search", params={"q": "Hystax", "source": "extra-public"}).json(), []
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
