"""Cancel an owned synthetic music job inside the media container and check child cleanup."""

import json, os, time, urllib.request


def call(path, body=None):
    req = urllib.request.Request(
        "http://127.0.0.1:8093" + path,
        headers={
            "Authorization": "Bearer " + os.environ["SERVICE_TOKEN"],
            "Content-Type": "application/json",
        },
        data=None if body is None else json.dumps(body).encode(),
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


job = call(
    "/jobs",
    dict(kind="music", prompt="Cancellation acceptance", music_prompt="Quiet piano", seconds=120),
)
start = time.monotonic()
while time.monotonic() - start < 300:
    job = call("/jobs/" + job["id"])
    if job["status"] == "running" and job.get("progress", {}).get("stage") == "music_loading":
        break
    time.sleep(0.5)
else:
    call("/jobs/" + job["id"] + "/cancel", {})
    raise RuntimeError("Own test job never reached model loading")
call("/jobs/" + job["id"] + "/cancel", {})
for _ in range(40):
    matches = []
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                cmd = open("/proc/" + name + "/cmdline", "rb").read().decode(errors="replace")
                if job["id"] in cmd and ("pipeline.py" in cmd or "audio_worker.py" in cmd):
                    matches.append(name)
            except OSError:
                pass
    if not matches:
        break
    time.sleep(0.5)
assert not matches, "Orphaned child processes: " + str(matches)
assert call("/jobs/" + job["id"])["status"] == "cancelled"
print(
    "PASS: cancellation during music model loading stops supervisor and child, status remains cancelled",
    flush=True,
)
