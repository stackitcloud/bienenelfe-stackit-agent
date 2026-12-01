"""Rank repository filenames and matching lines before limiting discovery results."""

import math, re, subprocess
from collections import Counter
from pathlib import Path


def words(text):
    return re.findall(r"[a-z0-9]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", text).lower())


def discover(root, query, accepts, limit=20):
    files = subprocess.check_output(
        ["git", "-C", str(root), "ls-files"], text=True, timeout=10
    ).splitlines()
    tokens = {path: words(path) for path in files if accepts(path)}
    frequencies = Counter(w for ws in tokens.values() for w in set(ws))
    n = max(1, len(tokens))
    terms = list(dict.fromkeys(words(query)))[:16]
    # Repository namespace words appearing in nearly every path are not discriminators.
    terms = [w for w in terms if frequencies[w] / n < 0.75 and len(w) > 1] or terms
    if not terms:
        return []
    weights = {w: 1 + math.log((n + 1) / (frequencies[w] + 1)) for w in terms}
    phrase = " ".join(terms)

    def rank(path, line):
        ws = tokens.get(path, [])
        path_text = " ".join(ws)
        body = set(words(line))
        matched = [w for w in terms if w in ws or w in body]
        score = sum(weights[w] * (4 if w in ws else 1) for w in matched)
        score *= len(matched) / len(terms)
        if phrase in path_text:
            score += sum(weights.values()) * 4
        else:
            adjacent = [
                terms[i : i + size]
                for size in range(2, len(terms))
                for i in range(len(terms) - size + 1)
            ]
            score += max(
                (
                    sum(weights[w] for w in part) * len(part) * 2
                    for part in adjacent
                    if " ".join(part) in path_text
                ),
                default=0,
            )
        if len(ws) > 0:
            score /= 1 + len(ws) * 0.03
        if any(w in ws for w in ("test", "testdata", "changelog")):
            score *= 0.5
        return score

    best = {}
    for path in tokens:
        score = rank(path, "")
        if score:
            best[path] = {
                "path": path,
                "line": 1,
                "text": "Repository path: " + path,
                "score": score,
            }
    pattern = "|".join(re.escape(w) for w in terms)
    # Do not discard later alphabetical paths before scoring: that used to hide server/network commands.
    output = subprocess.run(
        ["git", "-C", str(root), "grep", "-n", "-I", "-i", "-E", "-m", "2", "--", pattern],
        capture_output=True,
        text=True,
        timeout=20,
    )
    for row in output.stdout.splitlines():
        parts = row.split(":", 2)
        if len(parts) != 3:
            continue
        path, number, line = parts
        if path not in tokens:
            continue
        score = rank(path, line)
        if score > best.get(path, {}).get("score", 0):
            best[path] = {"path": path, "line": int(number), "text": line[:800], "score": score}
    return sorted(best.values(), key=lambda r: (-r["score"], r["path"]))[:limit]
