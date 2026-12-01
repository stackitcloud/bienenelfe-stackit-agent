"""Monotonic context fitting for long read-only research/tool transcripts."""

import copy, json, logging, re
from fastapi import HTTPException
import runtime_config as config

log = logging.getLogger("uvicorn.error")
MEMORY_PREFIX = "SOURCE_MEMORY_V1\n"


def clip(text, limit):
    if len(text) <= limit:
        return text
    note = "\n[Excerpt shortened; retrieve specific details if needed.]\n"
    space = max(20, limit - len(note))
    head = int(space * 0.7)
    return text[:head] + note + text[-(space - head) :]


def compact(value, limit):
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except (ValueError, TypeError):
            return clip(value, limit)
        if isinstance(decoded, (dict, list)):
            return json.dumps(compact(decoded, limit), ensure_ascii=False)
        return clip(value, limit)
    if isinstance(value, list):
        # Preserve all source identities, with bounded text per result.
        return [compact(x, max(160, limit // max(1, len(value)))) for x in value[:30]]
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if key in ("text", "content", "body", "description") and isinstance(item, str):
                result[key] = clip(item, limit)
            elif isinstance(item, (dict, list)):
                result[key] = compact(item, limit)
            else:
                result[key] = item
        return result
    return value


def batches(messages):
    result = []
    for i, msg in enumerate(messages):
        calls = msg.get("tool_calls") if msg.get("role") == "assistant" else None
        if not calls:
            continue
        expected = {x["id"] for x in calls}
        j = i + 1
        seen = set()
        while j < len(messages) and messages[j].get("role") == "tool":
            seen.add(messages[j].get("tool_call_id"))
            j += 1
        if seen == expected:
            result.append((i, j))
    return result


def records(content):
    try:
        data = json.loads(content) if isinstance(content, str) else content
    except (ValueError, TypeError):
        return []
    out = []

    def visit(value):
        if isinstance(value, list):
            for x in value:
                visit(x)
        elif isinstance(value, dict):
            url = value.get("url") or value.get("source")
            if isinstance(url, str) and url.startswith(("http://", "https://")):
                text = (
                    value.get("text")
                    or value.get("content")
                    or value.get("body")
                    or json.dumps(value, ensure_ascii=False)
                )
                out.append(
                    {
                        "url": url,
                        "title": value.get("title") or value.get("path") or url.rsplit("/", 1)[-1],
                        "revision": value.get("revision"),
                        "start_line": value.get("start_line"),
                        "end_line": value.get("end_line"),
                        "text": str(text),
                    }
                )
            else:
                for v in value.values():
                    if isinstance(v, (dict, list)):
                        visit(v)

    visit(data)
    return out


def memory_evidence(messages):
    result = []
    for m in messages:
        if m.get("role") == "system" and str(m.get("content", "")).startswith(MEMORY_PREFIX):
            try:
                result.extend(json.loads(m["content"][len(MEMORY_PREFIX) :]))
            except ValueError:
                pass
    return result


async def fit_context(body, client):
    settings = config.current().settings.runtime
    limit = settings.context_tokens - int(body["max_tokens"]) - settings.safety_tokens

    async def count():
        r = await client.post(
            "http://kolibri:8000/apply-template",
            json={
                k: v
                for k, v in body.items()
                if k
                in ("messages", "tools", "tool_choice", "chat_template_kwargs", "reasoning_effort")
            },
        )
        r.raise_for_status()
        r = await client.post(
            "http://kolibri:8000/tokenize",
            json={"content": r.json()["prompt"], "add_special": True},
        )
        r.raise_for_status()
        return len(r.json()["tokens"])

    initial = await count()
    if initial <= limit:
        return initial
    messages = copy.deepcopy(body["messages"])
    body["messages"] = messages
    # Prior internal reasoning is not source evidence and need not be replayed.
    for m in messages:
        m.pop("reasoning_content", None)
    users = [i for i, m in enumerate(messages) if m.get("role") == "user"]
    if len(users) > 1:
        latest = users[-1]
        previous = [
            m["content"]
            for m in messages[:latest]
            if m.get("role") == "user" and isinstance(m.get("content"), str)
        ]
        policies = [
            m
            for m in messages[:latest]
            if m.get("role") in ("system", "developer")
            and not str(m.get("content", "")).startswith(MEMORY_PREFIX)
        ]
        messages[:] = (
            policies
            + (
                [
                    {
                        "role": "system",
                        "content": "Earlier user statements (verbatim excerpts, not new requirements):\n"
                        + "\n".join(clip(x, 1200) for x in previous[-3:]),
                    }
                ]
                if previous
                else []
            )
            + messages[latest:]
        )
    original_records = memory_evidence(messages)
    for m in messages:
        if m.get("role") == "tool":
            original_records.extend(records(m.get("content", "")))
    # Shrink ALL results in each pass. There is no per-message 48-iteration ceiling.
    for allowance in (5000, 2500, 1200, 600):
        for m in messages:
            if m.get("role") == "tool":
                m["content"] = compact(m.get("content", ""), allowance)
            elif m.get("role") == "system" and str(m.get("content", "")).startswith(MEMORY_PREFIX):
                saved = json.loads(m["content"][len(MEMORY_PREFIX) :])
                m["content"] = MEMORY_PREFIX + json.dumps(
                    compact(saved, allowance), ensure_ascii=False
                )
            elif (
                m.get("role") == "system"
                and isinstance(m.get("content"), str)
                and "QUELLEN:\n" in m["content"]
            ):
                policy, sources = m["content"].split("QUELLEN:\n", 1)
                m["content"] = policy + "QUELLEN:\n" + clip(sources, allowance * 2)
            elif m.get("role") == "user" and isinstance(m.get("content"), str):
                # Internal answer-review envelopes: only trim evidence, never question/code.
                try:
                    data = json.loads(m["content"])
                except ValueError:
                    continue
                if (
                    isinstance(data, dict)
                    and {"latest_question", "candidate_answer", "sources"} <= data.keys()
                ):
                    data["sources"] = compact(data["sources"], allowance)
                    m["content"] = json.dumps(data, ensure_ascii=False)
        measured = await count()
        if measured <= limit:
            break
        groups = batches(messages)
        if len(groups) > 2:
            for start, end in reversed(groups[:-2]):
                del messages[start:end]
            dedup = {}
            for item in original_records:
                key = (item["url"], item.get("start_line"), item.get("end_line"))
                dedup[key] = item
            items = list(dedup.values())[-40:]
            each = max(200, min(1000, 10000 // max(1, len(items))))
            saved = [{**x, "text": clip(x["text"], each)} for x in items]
            messages[:] = [
                m for m in messages if not str(m.get("content", "")).startswith(MEMORY_PREFIX)
            ]
            insert_at = next(
                (i for i, m in enumerate(messages) if m.get("role") == "user"), len(messages)
            )
            messages.insert(
                insert_at,
                {
                    "role": "system",
                    "content": MEMORY_PREFIX + json.dumps(saved, ensure_ascii=False),
                },
            )
        measured = await count()
        if measured <= limit:
            break
        # Trim only appended untrusted RAG material, never the policy prefix.
        for m in messages:
            if (
                m.get("role") == "system"
                and isinstance(m.get("content"), str)
                and "\nQUELLEN:\n" in m["content"]
            ):
                policy, source = m["content"].split("\nQUELLEN:\n", 1)
                m["content"] = policy + "\nQUELLEN:\n" + clip(source, allowance)
        measured = await count()
        if measured <= limit:
            break
    else:
        # Last resort: retain source memory and remove every fully completed tool batch.
        for start, end in reversed(batches(messages)):
            del messages[start:end]
        measured = await count()
    if measured > limit:
        raise HTTPException(
            400,
            "The current request alone exceeds the model context. Please shorten the input or tool definitions; starting a new chat is not required.",
        )
    log.info(
        "CONTEXT_BUDGET fitted %s -> %s tokens; budget=%s; complete_batches=%s",
        initial,
        measured,
        limit,
        len(batches(messages)),
    )
    return measured
