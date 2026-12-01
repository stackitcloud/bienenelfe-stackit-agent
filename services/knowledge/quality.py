"""OpenAI-compatible SSE serialization; no model-as-judge answer gate."""

import json


def as_sse(answer):
    """Serialize the completed assistant response."""
    base = {k: answer[k] for k in ("id", "created", "model", "system_fingerprint") if k in answer}
    base["object"] = "chat.completion.chunk"
    for choice in answer.get("choices", []):
        msg = choice["message"]
        delta = {"role": "assistant"}
        if msg.get("content"):
            delta["content"] = msg["content"]
        if msg.get("tool_calls"):
            delta["tool_calls"] = [{"index": i, **tool} for i, tool in enumerate(msg["tool_calls"])]
        chunk = {
            **base,
            "choices": [{"index": choice.get("index", 0), "delta": delta, "finish_reason": None}],
        }
        yield "data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n"
        yield (
            "data: "
            + json.dumps(
                {
                    **base,
                    "choices": [
                        {
                            "index": choice.get("index", 0),
                            "delta": {},
                            "finish_reason": choice.get("finish_reason", "stop"),
                        }
                    ],
                }
            )
            + "\n\n"
        )
    if answer.get("usage"):
        yield "data: " + json.dumps({**base, "choices": [], "usage": answer["usage"]}) + "\n\n"
    yield "data: [DONE]\n\n"
