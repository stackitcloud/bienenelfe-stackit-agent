import asyncio, json, os
from urllib.parse import urlparse
import httpx, app
from research import run, required

Q = "Mit welchen tools kann ich vms einfach, möglichst automatisiert auf stackit migrieren?"


async def main():
    async with httpx.AsyncClient(timeout=300) as c:
        r = await c.post(
            "http://localhost:8090/v1/chat/completions",
            headers={"Authorization": "Bearer " + os.environ["SERVICE_TOKEN"]},
            json={
                "model": "STACKIT-Assistent",
                "messages": [{"role": "user", "content": Q}],
                "max_tokens": 2200,
                "stream": False,
            },
        )
        r.raise_for_status()
        d = r.json()
        pipeline = d["research_trace"]
        trace = pipeline["web"]
        print("TRACE", json.dumps(trace, ensure_ascii=False, indent=2), flush=True)
        ok = [x for x in trace["requests"] if x.get("http_status") == 200]
        hosts = {urlparse(x["url"]).hostname for x in ok}
        assert trace["search_performed"] and len(trace.get("search_result_urls", [])) > 0
        assert "hystax.com" in hosts and "cloudbase.it" in hosts, hosts
        repos = [x for x in ok if x.get("kind") == "repository_file"]
        assert repos and all(len(x.get("revision", "")) == 40 for x in repos)
        assert (
            pipeline["counts"]["planning_calls"] == 1
            and pipeline["counts"]["generation_calls"] <= 2
        )
        assert (
            pipeline["counts"]["index_searches"] <= 2
            and pipeline["counts"]["live_document_reads"] <= 8
        )
        answer = d["choices"][0]["message"]["content"]
        assert "Coriolis" in answer and ("Acura" in answer or "Hystax" in answer)
        assert "hystax.com/" in answer and "cloudbase.it/" in answer and "github.com/" in answer
        print("COUNTS", pipeline["counts"], flush=True)
        print("ANSWER", answer, flush=True)
        # Source acquisition failure must remain a failure, not turn into a claimed read.
        results = await asyncio.to_thread(app.search, Q, "framework", 3, [Q])

        def failed(url):
            raise RuntimeError("simulated source outage")

        _, failed_trace = run(Q, results, failed, app.extract, app.search, lambda *a, **kw: [])
        assert not any(x.get("http_status") == 200 for x in failed_trace["requests"])
        assert failed_trace["limitations"]
        print("Failed access correctly reported: OK", flush=True)


asyncio.run(main())
