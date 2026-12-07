#!/usr/bin/env python3
"""Public Open WebUI authentication smoke test; never print secrets."""

import json, os, pathlib, urllib.request, urllib.error

root = pathlib.Path(__file__).resolve().parents[2]
a = json.loads((root / ".local/webui-admin.json").read_text())
base = os.environ.get("KOLIBRI_AUTH_TEST_URL", a["url"]).rstrip("/")


def call(path, data=None, token=None):
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = "Bearer " + token
    req = urllib.request.Request(
        base + path, headers=h, data=json.dumps(data).encode() if data is not None else None
    )
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


for path in ["/api/models", "/api/v1/users/"]:
    try:
        call(path)
        raise AssertionError("Anonymous API access allowed")
    except urllib.error.HTTPError as e:
        assert e.code in (401, 403)
auth = call("/api/v1/auths/signin", {"email": a["email"], "password": a["password"]})
assert auth["role"] == "admin"
assert call("/api/config")["features"]["enable_signup"] is False
models = call("/api/models", token=auth["token"])
assert {"STACKIT-Assistent", "Bienenelfe-1.1"} <= {m["id"] for m in models["data"]}
print("HTTPS login, disabled public registration, protected APIs and both models: OK")
