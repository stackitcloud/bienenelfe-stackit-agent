import json, time, urllib.request
from pathlib import Path

a = json.loads(Path("/opt/kolibri/.secrets/admin.json").read_text())


def call(path, data=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(
        "http://127.0.0.1:3000" + path,
        headers=headers,
        data=json.dumps(data).encode() if data is not None else None,
    )
    with urllib.request.urlopen(req, timeout=200) as r:
        return json.load(r)


token = call("/api/v1/auths/signin", {"email": a["email"], "password": a["password"]})["token"]
models = call("/api/models", token=token)["data"]
model = next(x for x in models if x["id"] == "STACKIT-Assistent")
meta = model.get("info", {}).get("meta", model.get("meta", {}))
assert meta.get("toolIds") == [], "Native tool loops still enabled"
start = time.monotonic()
d = call(
    "/api/chat/completions",
    {
        "model": "STACKIT-Assistent",
        "messages": [{"role": "user", "content": "Welche flavor mot 4 cpu gibt es bei stackit?"}],
        "stream": False,
    },
    token,
)
Path("/tmp/bounded-webui-result.json").write_text(json.dumps(d, ensure_ascii=False, indent=2))
message = d["choices"][0]["message"]
answer = message.get("content", "")
assert answer and not message.get("tool_calls")
assert "pim.api.stackit.cloud" in answer
assert not any(
    x in answer.lower() for x in ("internal server error", "konnte innerhalb", "kontextbudget")
)
print("WebUI account login, model profile without native tool loops, PIM answer: PASS", flush=True)
print(
    "Seconds:",
    round(time.monotonic() - start, 1),
    "Counts:",
    d.get("research_trace", {}).get("counts"),
    flush=True,
)
