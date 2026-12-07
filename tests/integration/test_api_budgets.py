"""Verify public direct-profile output and long input using private operator credentials."""

import json, time, urllib.request
from pathlib import Path

admin = json.loads(Path(".local/webui-admin.json").read_text())
base = admin["url"].rstrip("/")


def call(path, body, token=None):
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = "Bearer " + token
    req = urllib.request.Request(base + path, data=json.dumps(body).encode(), headers=h)
    with urllib.request.urlopen(req, timeout=630) as r:
        return json.load(r)


token = call("/api/v1/auths/signin", {"email": admin["email"], "password": admin["password"]})[
    "token"
]
for case, prompt in [
    (
        "output",
        "Output exactly 350 numbered lines, numbered from 1 through 350. Every line must contain the number followed by: integration check completed successfully. Do not abbreviate, summarize, use ellipses, or add any introduction. Produce every line.",
    ),
    (
        "context",
        "Read the records below and return only the three values tagged START, MIDDLE and END.\nSTART: PINE\n"
        + "\n".join(
            ("MIDDLE: CEDAR\n" if i == 900 else "")
            + f"Record {i:04d}: alpha beta gamma delta epsilon zeta theta lambda."
            for i in range(1800)
        )
        + "\nEND: MAPLE",
    ),
]:
    start = time.monotonic()
    result = call(
        "/api/chat/completions",
        dict(
            model="Bienenelfe-1.1",
            stream=False,
            reasoning_effort="none",
            messages=[{"role": "user", "content": prompt}],
        ),
        token,
    )
    usage = result.get("usage", {})
    answer = result["choices"][0]["message"]["content"]
    finish = result["choices"][0].get("finish_reason")
    if case == "output":
        assert usage.get("completion_tokens", 0) > 2048, usage
        assert "350" in answer and finish == "stop", (finish, answer[-200:])
    else:
        assert usage.get("prompt_tokens", 0) > 16384, usage
        assert all(x in answer for x in ("PINE", "CEDAR", "MAPLE")), answer
    report = {
        "case": case,
        "elapsed_seconds": round(time.monotonic() - start, 1),
        "usage": usage,
        "finish_reason": finish,
        "result": "PASS",
    }
    Path(".local/context-" + case + "-result.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report), flush=True)
