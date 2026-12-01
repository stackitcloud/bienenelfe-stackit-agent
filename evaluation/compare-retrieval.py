#!/usr/bin/env python3
"""Compare ranking with original queries, fixed limits and verified references."""

import argparse, hashlib, json, os, time, urllib.request, sqlite3
from urllib.parse import urlencode
from pathlib import Path
import yaml
from evidence import coverage, validate_references, canonical


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--root", default=str(Path(__file__).resolve().parent))
    p.add_argument("--output", required=True)
    p.add_argument("--scope", choices=["global", "topic"], default="global")
    p.add_argument("--limit", type=int, default=12)
    args = p.parse_args()
    root = Path(args.root)
    original = yaml.safe_load((root / "cases.yaml").read_text())
    tasks = {c["id"]: c for c in original["cases"]}
    spec = yaml.safe_load((root / "evidence-cases.yaml").read_text())
    snap = yaml.safe_load((root / "evidence-snapshot.yaml").read_text())
    validate_references(spec, snap)
    if any(tasks[c["id"]]["split"] != "development" for c in spec["cases"]):
        raise ValueError("Comparison may not use holdout tasks")
    if not 1 <= args.limit <= 100:
        raise ValueError("Invalid comparison limit")
    spec["cases"] = spec["cases"][: args.limit]
    token = os.environ["SERVICE_TOKEN"]
    headers = {"Authorization": "Bearer " + token}
    rows = []
    with Path(args.output).open("x") as log:
        meta = {
            "type": "run",
            "comparison": "rrf-vs-crossencoder",
            "query_rewriting": False,
            "source_scope": args.scope,
            "result_limit": 8,
            "reference_sha256": hashlib.sha256(
                (root / "evidence-cases.yaml").read_bytes()
            ).hexdigest(),
            "catalog_sha256": hashlib.sha256((root / "cases.yaml").read_bytes()).hexdigest(),
            "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "notice": "Document/passages diagnostics only; no factual answer scoring.",
        }
        meta["implementation"] = {
            name: hashlib.sha256(Path("/app/" + name).read_bytes()).hexdigest()
            for name in ("app.py", "passages.py", "ranking.py")
        }
        with urllib.request.urlopen("http://semantic:8091/health", timeout=10) as response:
            meta["semantic"] = json.load(response)
        if meta["semantic"]["status"] != "ready":
            raise RuntimeError("Comparison requires a completed semantic index")
        log.write(json.dumps(meta) + "\n")
        for case in spec["cases"]:
            row = {"type": "case", "id": case["id"]}
            hashes = []
            for mode in ("baseline", "reranker"):
                started = time.monotonic()
                try:
                    params = {
                        "q": tasks[case["id"]]["retrieval_query"],
                        "rewrite": "false",
                        "rerank": str(mode == "reranker").lower(),
                    }
                    if args.scope == "topic":
                        params["source"] = tasks[case["id"]]["topic"]
                    url = "http://127.0.0.1:8090/search?" + urlencode(params)
                    with urllib.request.urlopen(
                        urllib.request.Request(url, headers=headers), timeout=120
                    ) as response:
                        sources = json.load(response)
                    audits = [s["ranking"] for s in sources if s.get("ranking")]
                    audit = audits[0] if audits else {}
                    hashes.append(audit.get("candidate_sha256"))
                    if audit.get("candidate_ids"):
                        with sqlite3.connect("/data/knowledge.db") as db:
                            placeholders = ",".join("?" for _ in audit["candidate_ids"])
                            pool = [
                                {"id": r[0], "url": r[1], "text": ""}
                                for r in db.execute(
                                    "SELECT id,url FROM documents WHERE id IN ("
                                    + placeholders
                                    + ")",
                                    audit["candidate_ids"],
                                )
                            ]
                        audit["pool_document_coverage"] = coverage(case, pool)["document_coverage"]
                    # Keep only public source metadata in the exported comparison artifact.
                    row[mode] = {
                        "coverage": coverage(case, sources),
                        "ranking": audit,
                        "sources": [
                            {
                                k: s.get(k)
                                for k in (
                                    "id",
                                    "source",
                                    "url",
                                    "title",
                                    "revision",
                                    "rerank_score",
                                )
                            }
                            for s in sources
                        ],
                    }
                except Exception as exc:
                    row[mode] = {"error": type(exc).__name__}
                row[mode]["seconds"] = round(time.monotonic() - started, 3)
            row["same_candidate_pool"] = (
                len(hashes) == 2 and hashes[0] is not None and hashes[0] == hashes[1]
            )
            rows.append(row)
            log.write(json.dumps(row, ensure_ascii=False) + "\n")
            log.flush()
            print(
                json.dumps(
                    {
                        "id": case["id"],
                        "same_pool": row["same_candidate_pool"],
                        **{
                            m: {
                                "document": row[m].get("coverage", {}).get("document_coverage"),
                                "passage": row[m]
                                .get("coverage", {})
                                .get("passage_anchor_coverage"),
                                "status": row[m].get("ranking", {}).get("status"),
                                "seconds": row[m]["seconds"],
                            }
                            for m in ("baseline", "reranker")
                        },
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )


if __name__ == "__main__":
    main()
