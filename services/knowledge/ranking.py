"""Optional relevance ranking. Never adds documents or changes their evidence text."""

import hashlib, json, math, time
import httpx


def candidate_hash(items):
    return hashlib.sha256(
        json.dumps(
            [(x["id"], hashlib.sha256(x.get("text", "").encode()).hexdigest()) for x in items],
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


def rank(query, items, settings, token, enabled=None):
    enabled = settings.enabled if enabled is None else enabled
    pool = items[: settings.candidates]
    audit = {
        "enabled": enabled,
        "status": "disabled",
        "candidate_count": len(pool),
        "candidate_ids": [x["id"] for x in pool],
        "candidate_sha256": candidate_hash(pool),
    }
    if not enabled or not pool:
        return items, audit
    started = time.monotonic()
    try:
        texts = [
            (x.get("title", "") + "\n" + x.get("text", ""))[: settings.excerpt_chars] for x in pool
        ]
        response = httpx.post(
            "http://semantic:8091/rerank",
            json={"query": query[:2000], "texts": texts},
            headers={"Authorization": "Bearer " + token},
            timeout=settings.timeout_seconds,
        )
        response.raise_for_status()
        data = response.json()
        scores = data["scores"]
        # A partial or malformed response must not silently exclude candidates.
        if len(scores) != len(pool) or {x["index"] for x in scores} != set(range(len(pool))):
            raise ValueError("Invalid reranker permutation")
        if any(
            type(x["index"]) is not int
            or not isinstance(x["score"], (int, float))
            or not math.isfinite(x["score"])
            for x in scores
        ):
            raise ValueError("Invalid reranker score")
        ordered = sorted(scores, key=lambda x: (-x["score"], x["index"]))
        result = [{**pool[x["index"]], "rerank_score": x["score"]} for x in ordered] + items[
            len(pool) :
        ]
        audit.update(status="applied", model=data["model"], revision=data["revision"])
    except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError) as exc:
        result = items
        audit.update(status="fallback", error=type(exc).__name__)
    audit["seconds"] = round(time.monotonic() - started, 3)
    return result, audit
