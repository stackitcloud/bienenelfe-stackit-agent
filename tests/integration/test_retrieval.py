"""Live regression suite. Run inside the knowledge container; secrets stay in env."""

import os, httpx

H = {"Authorization": "Bearer " + os.environ["SERVICE_TOKEN"]}
Q = "Mit welchen tools kann ich vms einfach, möglichst ohne sie anfassen zu müssen auf stackit migrieren?"
with httpx.Client(timeout=240, headers=H) as c:
    for scope in ["framework", "docs", ""]:
        r = c.get(
            "http://localhost:8090/search", params={"q": Q, **({"source": scope} if scope else {})}
        )
        r.raise_for_status()
        rows = r.json()
        urls = [x["url"] for x in rows]
        assert any("/cloudbase-coriolis/" in u for u in urls), scope
        assert any("/hystax-acura-live-migration/" in u for u in urls), scope
        text = " ".join(x["text"] for x in rows).lower()
        assert "agentless" in text or "agentenlos" in text
        print(
            "Product-free migration question, scope",
            scope or "all",
            ": original Coriolis and Acura assets found",
            flush=True,
        )
    r = c.get("http://localhost:8090/pim/flavors", params={"vcpus": 4})
    r.raise_for_status()
    catalog = r.json()
    assert catalog["count"] > 0 and all(x["vcpus"] == 4 for x in catalog["flavors"])
    print("Structured CPU filter preserved:", catalog["count"], flush=True)
    state = c.get("http://semantic:8091/health").json()
    assert state["status"] == "ready" and state["documents"] > 5000
    print("Semantic index ready:", state, flush=True)
    r = c.get(
        "http://localhost:8090/web/search",
        params={
            "q": "Mit welchen Tools kann ich VMs ohne Installation eines Agenten nach STACKIT migrieren?"
        },
    )
    r.raise_for_status()
    rows = r.json()
    urls = [x["url"] for x in rows]
    assert any("/cloudbase-coriolis/" in u for u in urls) and any(
        "/hystax-acura-live-migration/" in u for u in urls
    )
    assert sum(x.get("discovery") == "public_source_index_then_live_fetch" for x in rows) >= 2
    print("Public search and transparently labelled live article fallback: OK", flush=True)
