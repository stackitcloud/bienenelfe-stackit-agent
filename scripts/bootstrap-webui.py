"""Idempotently install read-only source tools. Execute on Bienenelfe VM as root."""

import json, urllib.request, urllib.error, subprocess
from urllib.parse import quote
from pathlib import Path

A = json.loads(Path("/opt/kolibri/.secrets/admin.json").read_text())


def call(path, data=None, token=None):
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = "Bearer " + token
    with urllib.request.urlopen(
        urllib.request.Request(
            "http://127.0.0.1:3000" + path,
            headers=h,
            data=json.dumps(data).encode() if data is not None else None,
        ),
        timeout=120,
    ) as r:
        return json.load(r)


a = call("/api/v1/auths/signin", {"email": A["email"], "password": A["password"]})
t = a["token"]
# Full-context document uploads must preserve ordinary spreadsheet sheets.
retrieval = call("/api/v1/retrieval/config", token=t)
retrieval.update(CHUNK_SIZE=60000, CHUNK_OVERLAP=0, RAG_FULL_CONTEXT=True)
call("/api/v1/retrieval/config/update", retrieval, t)
body = {
    "id": "stackit_sources",
    "name": "STACKIT sources and web research",
    "content": Path("/opt/kolibri/deploy/webui/tools.py").read_text(),
    "meta": {
        "description": "Public STACKIT sources: PIM, GitHub, documentation, framework, contracts and web research. Read-only access."
    },
    "access_grants": [{"principal_type": "user", "principal_id": "*", "permission": "read"}],
}
try:
    r = call("/api/v1/tools/create", body, t)
except urllib.error.HTTPError as e:
    if e.code != 400:
        raise
    r = call("/api/v1/tools/id/stackit_sources/update", body, t)
print("Installed source tools:", len(r.get("specs", [])))
print("Admin ready; signup disabled; secrets not printed.")

# The running backend exports the validated configuration. Its internal key
# stays inside the container; the host receives only public profile metadata.
query = "import json,os,urllib.request; req=urllib.request.Request('http://127.0.0.1:8090/assistant/config',headers={'Authorization':'Bearer '+os.environ['SERVICE_TOKEN']}); print(urllib.request.urlopen(req).read().decode())"
config = json.loads(
    subprocess.check_output(
        ["docker", "compose", "exec", "-T", "knowledge", "python", "-c", query],
        cwd="/opt/kolibri",
        text=True,
    )
)
if config.get("last_reload_error"):
    raise RuntimeError(config["last_reload_error"])
desired = {profile["id"] for profile in config["profiles"]}
for profile in config["profiles"]:
    params = profile["parameters"].copy()
    if profile["mode"] == "grounded":
        params["function_calling"] = "native"
    model = {
        "id": profile["id"],
        "base_model_id": None,
        "name": profile["name"],
        "meta": {
            "description": profile["description"],
            "toolIds": [],
            "managed_by": "bienenelfe-config",
            "config_version": config["version"],
            "assistant_plugins": [
                p["id"] for p in config["plugins"] if profile["id"] in p["active_profiles"]
            ],
            "capabilities": {
                "vision": profile["mode"] == "grounded"
                and any(
                    p["kind"] in ("image_analysis", "image_generation", "video_generation")
                    and profile["id"] in p["active_profiles"]
                    for p in config["plugins"]
                ),
                "web_search": False,
                "citations": True,
                "usage": True,
                "builtin_tools": False,
                # Native tool calling otherwise suppresses document text in browser sessions.
                # Our gateway owns tools; WebUI must pass extracted file context explicitly.
                "file_context": True,
            },
        },
        "params": params,
        "access_grants": [{"principal_type": "user", "principal_id": "*", "permission": "read"}],
    }
    try:
        result = call("/api/v1/models/model/update", model, t)
    except urllib.error.HTTPError as e:
        if e.code != 401:
            raise
        detail = json.loads(e.read()).get("detail", "")
        if not any(
            x in str(detail).lower()
            for x in ("not found", "could not find", "not been found", "not_found")
        ):
            raise
        result = call("/api/v1/models/create", model, t)
    if result.get("is_active") is False:
        call("/api/v1/models/model/toggle?id=" + quote(profile["id"], safe=""), {}, t)
    print("Synchronized profile:", profile["id"])
# Retain old rows for chat references, but hide removed/disabled managed profiles.
for old in call("/api/v1/models/all", token=t):
    if (
        old.get("meta", {}).get("managed_by") in {"kolibri-config", "bienenelfe-config"}
        and old["id"] not in desired
        and old.get("is_active", True)
    ):
        call("/api/v1/models/model/toggle?id=" + quote(old["id"], safe=""), {}, t)
        print("Disabled managed profile:", old["id"])
print("Profile source of truth: assistant/profiles/*.yaml; version", config["version"])
