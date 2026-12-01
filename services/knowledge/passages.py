"""Select bounded passages from the actual document, retaining heading context."""

import math, re


def excerpt(body, title, terms, semantic_fragment=None, limit=4500, document_limit=64000):
    body = body[:document_limit]
    lower = body.casefold()
    positions = {0}
    weighted = []
    for term in dict.fromkeys(t.casefold() for t in terms if 2 < len(t) < 100):
        hits = [m.start() for m in re.finditer(re.escape(term), lower)]
        if hits:
            weighted.append((term, 1 / math.sqrt(len(hits)), hits))
    # Rare query terms take priority when limiting the number of windows.
    for _, _, hits in sorted(weighted, key=lambda x: len(x[2])):
        for start in hits[:8]:
            positions.add(max(0, start - 180))
        if len(positions) > 64:
            break
    semantic = body.find(semantic_fragment) if semantic_fragment else -1
    if semantic >= 0:
        positions.add(max(0, semantic - 180))

    def score(start):
        window = lower[start : start + min(limit, 1800)]
        lexical = sum(weight for term, weight, _ in weighted if term in window)
        return lexical + (0.25 if semantic >= 0 and start <= semantic < start + 1800 else 0)

    start = max(sorted(positions), key=score)
    # Prefer a complete line if there is a nearby line boundary.
    line = body.rfind("\n", max(0, start - 100), start)
    if line >= 0:
        start = line + 1
    end = min(len(body), start + limit)
    headings = []
    for match in re.finditer(r"(?m)^(#{1,6})\s+(.+)$", body[:start]):
        level = len(match[1])
        headings = [h for h in headings if h[0] < level]
        headings.append((level, match[2].strip()))
    context = " > ".join(h[1] for h in headings)[-300:]
    prefix = (title + "\n" + ("Abschnitt: " + context + "\n" if context else ""))[:500]
    text = prefix + body[start : min(end, start + max(0, limit - len(prefix)))]
    return text, {
        "start_char": start,
        "end_char": start + len(text) - len(prefix),
        "document_chars_considered": len(body),
        "section": context,
    }
