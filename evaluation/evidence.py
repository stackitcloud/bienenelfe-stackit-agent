"""Document and passage coverage, not semantic truth or answer correctness."""

import re, hashlib
from urllib.parse import urlparse, unquote


def normalize(text):
    return " ".join(text.casefold().split())


def canonical(url):
    p = urlparse(url)
    host = (p.hostname or "").removeprefix("www.")
    path = unquote(p.path).rstrip("/")
    if host == "github.com":
        path = re.sub(r"/blob/[^/]+/", "/blob/REV/", path)
    if host in ("framework.stackit.cloud", "docs.stackit.cloud"):
        path = re.sub(r"^/de/", "/", path)
    return host + path


def validate_references(spec, snapshot):
    docs = {d["id"]: d for d in snapshot["documents"]}
    for doc in docs.values():
        if hashlib.sha256(doc["text"].encode()).hexdigest() != doc["sha256"]:
            raise ValueError("Snapshot content hash mismatch")
    for case in spec["cases"]:
        for group in case["groups"]:
            doc = docs[group["id"]]
            if hashlib.sha256(doc["text"].encode()).hexdigest() != group["reference_sha256"]:
                raise ValueError("Reference content hash mismatch")
            if canonical(doc["url"]) != canonical(group["reference_url"]):
                raise ValueError("Reference URL mismatch")
            if not all(normalize(a) in normalize(doc["text"]) for a in group["passage_anchors"]):
                raise ValueError("Reference anchor absent in " + group["id"])


def coverage(case, sources):
    groups = []
    for group in case["groups"]:
        matches = [x for x in sources if canonical(x["url"]) == canonical(group["reference_url"])]
        passages = [normalize(x.get("text", "")) for x in matches]
        anchors = group["passage_anchors"]
        # Co-occurrence is measured within one returned passage, not across unrelated documents.
        anchors_present = any(all(normalize(term) in text for term in anchors) for text in passages)
        groups.append(
            {
                "id": group["id"],
                "document_found": bool(matches),
                "anchors_in_passage": anchors_present,
                "rank": next(
                    (
                        i + 1
                        for i, x in enumerate(sources)
                        if canonical(x["url"]) == canonical(group["reference_url"])
                    ),
                    None,
                ),
            }
        )
    return {
        "groups": groups,
        "document_coverage": sum(g["document_found"] for g in groups) / len(groups),
        "passage_anchor_coverage": sum(g["anchors_in_passage"] for g in groups) / len(groups),
        "all_required_documents": all(g["document_found"] for g in groups),
        "all_required_passages": all(g["anchors_in_passage"] for g in groups),
        "answer_factual_accuracy": None,
    }
