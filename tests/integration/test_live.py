"""Run on VM. Never writes tokens/passwords to standard output."""

import json, urllib.request, urllib.error, time, os
from pathlib import Path

A = json.loads(Path("/opt/kolibri/.secrets/admin.json").read_text())


def request(path, data=None, token=None, base="http://127.0.0.1:3000"):
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = "Bearer " + token
    r = urllib.request.urlopen(
        urllib.request.Request(
            base + path, data=json.dumps(data).encode() if data is not None else None, headers=h
        ),
        timeout=240,
    )
    return json.load(r)


a = request("/api/v1/auths/signin", {"email": A["email"], "password": A["password"]})
token = a["token"]
assert a["role"] == "admin"
print("Admin login: OK")
config = request("/api/config")
assert config["features"]["enable_signup"] is False
print("Public signup disabled: OK")
mods = request("/api/models", token=token)
print("Models:", [m["id"] for m in mods.get("data", [])])
for model, prompt in [
    ("Bienenelfe-1.1", "Antworte nur mit: bereit"),
    (
        "STACKIT-Assistent",
        "Wie kann ich zum STACKIT Cloud Framework beitragen? Bitte mit konkreten Quellen.",
    ),
]:
    d = request(
        "/api/chat/completions",
        {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "max_tokens": 600,
        },
        token,
    )
    text = d["choices"][0]["message"]["content"]
    assert text.strip()
    print(model + ": " + text[:2200])
for path in ["/api/models", "/api/v1/users/"]:
    try:
        request(path)
        raise AssertionError("Anonymous access allowed " + path)
    except urllib.error.HTTPError as e:
        assert e.code in (401, 403)
print("Anonymous protected API: OK")
