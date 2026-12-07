import json, secrets, time, urllib.request, urllib.error
from pathlib import Path

A = json.loads(Path("/opt/kolibri/.secrets/admin.json").read_text())


def call(path, data=None, token=None, method=None):
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = "Bearer " + token
    req = urllib.request.Request(
        "http://127.0.0.1:3000" + path,
        headers=h,
        data=json.dumps(data).encode() if data is not None else None,
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        print("HTTP failure", path, e.code, e.read().decode()[:700])
        raise


t = call("/api/v1/auths/signin", {"email": A["email"], "password": A["password"]})["token"]
email = "kolibri-smoke-" + str(int(time.time())) + "@example.com"
pw = secrets.token_urlsafe(24)
u = call(
    "/api/v1/auths/add",
    {"email": email, "password": pw, "name": "Temporary access test", "role": "user"},
    t,
)
id = u["id"]
try:
    login = call("/api/v1/auths/signin", {"email": email, "password": pw})
    assert login["role"] == "user"
    ut = login["token"]
    mods = call("/api/models", token=ut)
    assert "STACKIT-Assistent" in [m["id"] for m in mods["data"]]
    print("Regular user can see STACKIT assistant: OK")
    tools = call("/api/v1/tools/", token=ut)
    assert any(x["id"] == "stackit_sources" for x in tools)
    print("Regular user source tool access: OK")
    d = call(
        "/api/chat/completions",
        {
            "model": "Bienenelfe-1.1",
            "messages": [{"role": "user", "content": "Antworte nur mit: bereit"}],
            "stream": False,
            "max_tokens": 200,
        },
        ut,
    )
    assert d["choices"][0]["message"]["content"].strip()
    print("Regular user inference: OK")
    try:
        call("/api/v1/users/default/permissions", token=ut)
        raise AssertionError("Admin access allowed")
    except urllib.error.HTTPError as e:
        assert e.code in (401, 403)
        print("Regular user cannot administer users: OK")
finally:
    call("/api/v1/users/" + id, token=t, method="DELETE")
    print("Temporary user deleted.")
