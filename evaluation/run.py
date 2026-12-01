#!/usr/bin/env python3
"""Reproducible evaluation; automatic diagnostics are not factual quality scores."""

import argparse, datetime, hashlib, json, os, re, time, urllib.request, urllib.error
from pathlib import Path
import yaml
from scenarios import check_turn, reference_case


def load(path):
    return yaml.safe_load(Path(path).read_text())


def digest(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def validate(catalog):
    assert catalog.get("schema_version") == 1, "Unsupported schema"
    seen = set()
    for case in catalog["cases"]:
        assert case["id"] not in seen, "Duplicate case ID"
        seen.add(case["id"])
        assert case["split"] in ("development", "holdout")
        assert case["review_status"] in ("pending", "approved")
        assert case["reference_sources"] and case["rubric"] and case["messages"]
        assert all(m["role"] == "user" and m["content"].strip() for m in case["messages"])
        assert all(u.startswith("https://") for u in case["reference_sources"])
    return catalog["cases"]


def api(url, body, key, timeout=210):
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(
        url, data=json.dumps(body).encode() if body is not None else None, headers=headers
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.load(response)


def matches(url, reference):
    def norm(x):
        return re.sub(r"^https?://(?:www\.)?", "", x.lower()).rstrip("/")

    u, r = norm(url), norm(reference)
    return u == r or u.startswith(r + "/") or u.startswith(r + "?")


def diagnostics(case, answer, sources):
    # A root/repository match measures source family, not supporting evidence.
    hits = [
        any(matches(s.get("url", ""), ref) for s in sources) for ref in case["reference_sources"]
    ]
    return {
        "nonempty": None if answer is None else bool(answer.strip()),
        "reference_link_present": None
        if answer is None
        else bool(re.search(r"https://\S+", answer)),
        "source_family_coverage": sum(hits) / len(hits),
        "source_count": len(sources),
        "manual_quality_score": None,
        "reference_review": case["review_status"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", default=str(Path(__file__).with_name("cases.yaml")))
    parser.add_argument(
        "--backends", default=str(Path(__file__).with_name("backends.example.yaml"))
    )
    parser.add_argument("--backend", default="assistant")
    parser.add_argument(
        "--mode", choices=["retrieval", "end-to-end", "frozen"], default="retrieval"
    )
    parser.add_argument("--split", choices=["development", "holdout"], default="development")
    parser.add_argument("--ids", help="Comma-separated case IDs")
    parser.add_argument("--limit", type=int, default=6)
    parser.add_argument("--snapshot", help="Required for frozen evidence replay")
    parser.add_argument("--output", required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    cases = validate(load(args.cases))
    if args.ids:
        ids = set(args.ids.split(","))
        assert ids <= {c["id"] for c in cases}, "Unknown case ID"
        cases = [c for c in cases if c["id"] in ids]
        assert all(c["split"] == args.split for c in cases), "Case selection crosses split boundary"
    else:
        cases = [c for c in cases if c["split"] == args.split]
    assert 1 <= args.limit <= 100
    cases = cases[: args.limit]
    backend = load(args.backends)["backends"][args.backend]
    if args.mode == "frozen" and backend.get("kind") != "inference":
        raise ValueError("Frozen replay requires an inference endpoint without its own retrieval")
    if args.mode in ("retrieval", "end-to-end") and backend.get("kind") != "assistant":
        raise ValueError("This mode requires the assistant endpoint")
    if args.mode == "frozen" and backend.get("kind") != "inference":
        raise ValueError("Frozen replay requires a direct inference backend")
    if args.mode in ("retrieval", "end-to-end") and backend.get("kind") != "assistant":
        raise ValueError("This mode requires the assistant backend")
    from urllib.parse import urlparse

    endpoint = urlparse(backend["base_url"])
    if (
        endpoint.scheme not in ("http", "https")
        or not endpoint.hostname
        or endpoint.username
        or endpoint.password
        or endpoint.query
        or endpoint.fragment
    ):
        raise ValueError("Invalid backend URL")
    if args.check:
        print(
            json.dumps(
                {
                    "valid": True,
                    "selected": len(cases),
                    "split": args.split,
                    "pending_review": sum(c["review_status"] != "approved" for c in cases),
                }
            )
        )
        return
    if args.mode == "frozen":
        assert args.snapshot, "Frozen mode needs a versioned evidence snapshot"
        snapshot = load(args.snapshot)
        for doc in snapshot["documents"]:
            assert hashlib.sha256(doc["text"].encode()).hexdigest() == doc["sha256"], (
                "Snapshot content hash mismatch"
            )
        docs = {d["id"]: d for d in snapshot["documents"]}
        for case in cases:
            assert case.get("evidence_ids") and all(i in docs for i in case["evidence_ids"]), (
                "Missing frozen evidence for " + case["id"]
            )
    key = os.environ.get(backend.get("api_key_env", ""), "")
    if backend.get("api_key_env") and not key:
        raise SystemExit("Required API key environment variable is missing; value not printed")
    base = backend["base_url"].rstrip("/")
    output = Path(args.output)
    # No append/reuse of old results: each run is a separate artifact.
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x") as log:
        metadata = {
            "type": "run",
            "at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "mode": args.mode,
            "split": args.split,
            "backend": args.backend,
            "model": backend["model"],
            "catalog_sha256": digest(load(args.cases)),
            "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "parameters": backend.get("parameters", {}),
            "snapshot_sha256": digest(snapshot) if args.mode == "frozen" else None,
            "notice": "Automatic diagnostics are not factual correctness or evidence entailment scores.",
        }
        log.write(json.dumps(metadata, ensure_ascii=False) + "\n")
        log.flush()
        for case in cases:
            started = time.monotonic()
            row = {
                "type": "case",
                "id": case["id"],
                "topic": case["topic"],
                "mode": args.mode,
                "manual_review": None,
            }
            try:
                if args.mode == "retrieval":
                    from urllib.parse import urlencode

                    root = base.removesuffix("/v1")
                    sources = api(
                        root + "/search?" + urlencode({"q": case["retrieval_query"]}), None, key
                    )
                    row.update(
                        sources=[
                            {
                                k: r.get(k)
                                for k in (
                                    "id",
                                    "source",
                                    "url",
                                    "title",
                                    "revision",
                                    "retrieved_at",
                                )
                            }
                            for r in sources
                        ],
                        diagnostics=diagnostics(case, None, sources),
                    )
                else:
                    history = []
                    turns = []
                    reports = []
                    row["turns"] = turns
                    if args.mode == "frozen":
                        evidence = [docs[i] for i in case["evidence_ids"]]
                        text = "\n\n".join(d["url"] + "\n" + d["text"] for d in evidence)
                        if len(text) > 45000:
                            raise ValueError("Evidence exceeds fixed replay character budget")
                        history = [
                            {
                                "role": "system",
                                "content": "Answer the task in the requested language using these public sources. Identify missing evidence and cite sources. Do not invent facts.\n"
                                + text,
                            }
                        ]
                    for message in case["messages"]:
                        previous = next(
                            (m["content"] for m in reversed(history) if m["role"] == "assistant"),
                            None,
                        )
                        history.append(message)
                        answer = api(
                            base + "/chat/completions",
                            {
                                "model": backend["model"],
                                "messages": history,
                                "stream": False,
                                **backend.get("parameters", {}),
                            },
                            key,
                        )
                        content = answer["choices"][0]["message"].get("content") or ""
                        history.append({"role": "assistant", "content": content})
                        turns.append(answer)
                        report = check_turn(
                            case,
                            len(turns) - 1,
                            content,
                            answer.get("research_trace", {}),
                            previous,
                        )
                        if report is not None:
                            reports.append(report)
                            row["turn_diagnostics"] = reports
                            row["automatic_checks_failed"] = any(
                                t["failed_checks"] for t in reports
                            )
                    sources = (
                        answer.get("research_trace", {}).get("sources", [])
                        if args.mode == "end-to-end"
                        else evidence
                    )
                    row.update(
                        turns=turns,
                        diagnostics=diagnostics(
                            reference_case(case, len(turns) - 1), content, sources
                        ),
                    )
            except Exception as exc:
                # Do not serialize request headers or arbitrary exception bodies.
                row.update(error=type(exc).__name__, http_status=getattr(exc, "code", None))
            if row.get("turn_diagnostics"):
                row["turn_failures"] = [
                    {
                        "turn": t["turn"],
                        "failed_checks": t["failed_checks"],
                        "manual_review_required": bool(t.get("manual_rubric")),
                    }
                    for t in row["turn_diagnostics"]
                ]
            row["seconds"] = round(time.monotonic() - started, 3)
            log.write(json.dumps(row, ensure_ascii=False) + "\n")
            log.flush()
            print(
                json.dumps(
                    {
                        k: row[k]
                        for k in (
                            "id",
                            "seconds",
                            "error",
                            "http_status",
                            "diagnostics",
                            "automatic_checks_failed",
                        )
                        if k in row
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )


if __name__ == "__main__":
    main()
