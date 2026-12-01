import json, time, urllib.request
from pathlib import Path

a = json.loads((Path(__file__).resolve().parents[2] / ".local/webui-admin.json").read_text())
base = a["url"].rstrip("/")
req = urllib.request.Request(
    base + "/api/v1/auths/signin",
    headers={"Content-Type": "application/json"},
    data=json.dumps({"email": a["email"], "password": a["password"]}).encode(),
)
with urllib.request.urlopen(req, timeout=30) as r:
    token = json.load(r)["token"]
body = {
    "model": "STACKIT-Assistent",
    "messages": [
        {
            "role": "user",
            "content": "Zeige die technischen Daten von n2.28d.g2 aus dem PIM-Katalog.",
        }
    ],
    "stream": True,
}
req = urllib.request.Request(
    base + "/api/chat/completions",
    headers={"Content-Type": "application/json", "Authorization": "Bearer " + token},
    data=json.dumps(body).encode(),
)
text = ""
done = False
events = 0
start = time.monotonic()
with urllib.request.urlopen(req, timeout=200) as r:
    for line in r:
        line = line.decode().strip()
        if not line.startswith("data: "):
            continue
        if line == "data: [DONE]":
            done = True
            continue
        d = json.loads(line[6:])
        events += 1
        for choice in d.get("choices", []):
            text += choice.get("delta", {}).get("content", "")
assert done and text and "n2.28d.g2" in text and "pim.api.stackit.cloud" in text
assert "konnte innerhalb" not in text
print(
    "Public HTTPS login + WebUI SSE completion: PASS; seconds:",
    round(time.monotonic() - start, 1),
    "events:",
    events,
)
