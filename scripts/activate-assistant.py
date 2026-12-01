"""Publish a validated bundle and synchronize only application-managed UI profiles.

Run as root on the inference VM. Credentials never enter the knowledge container.
"""

import json, os, re, subprocess, sys
from pathlib import Path

ROOT = Path("/opt/kolibri")
CONFIG = ROOT / "assistant"


def container_api(method, path):
    program = "import os,sys,urllib.request; method,path=sys.argv[1:]; r=urllib.request.Request('http://127.0.0.1:8090'+path,headers={'Authorization':'Bearer '+os.environ['SERVICE_TOKEN']},data=b'{}' if method=='POST' else None,method=method); print(urllib.request.urlopen(r,timeout=30).read().decode())"
    result = subprocess.check_output(
        ["docker", "compose", "exec", "-T", "knowledge", "python", "-c", program, method, path],
        cwd=ROOT,
        text=True,
    )
    return json.loads(result)


def point(target):
    temporary = CONFIG / ".next-current"
    temporary.unlink(missing_ok=True)
    temporary.symlink_to(target)
    os.replace(temporary, CONFIG / "current")


def activate(revision):
    if not re.fullmatch(r"[a-f0-9]{64}", revision):
        raise ValueError("Revision must be a complete SHA-256 value")
    target = "releases/" + revision
    candidate = subprocess.check_output(
        [
            "docker",
            "compose",
            "exec",
            "-T",
            "knowledge",
            "python",
            "/app/runtime_config.py",
            "check",
            "/config/" + target,
            "--online",
        ],
        cwd=ROOT,
        text=True,
    )
    if json.loads(candidate)["version"] != revision:
        raise ValueError("Bundle content does not match its revision")
    current = CONFIG / "current"
    previous = os.readlink(current) if current.is_symlink() else None
    point(target)
    try:
        active = container_api("POST", "/assistant/config/reload")
        if active["version"] != revision:
            raise ValueError("Backend did not activate the requested revision")
        subprocess.run(["python3", str(ROOT / "scripts/bootstrap-webui.py")], cwd=ROOT, check=True)
    except Exception:
        if previous:
            point(previous)
        else:
            current.unlink(missing_ok=True)
        try:
            container_api("POST", "/assistant/config/reload")
            subprocess.run(
                ["python3", str(ROOT / "scripts/bootstrap-webui.py")], cwd=ROOT, check=True
            )
        except Exception as rollback_error:
            print(
                "UI/config rollback needs attention:",
                type(rollback_error).__name__,
                file=sys.stderr,
            )
        raise
    print("Activated assistant configuration:", revision)


if __name__ == "__main__":
    if sys.argv[1] == "status":
        print(json.dumps(container_api("GET", "/assistant/config"), ensure_ascii=False, indent=2))
    else:
        activate(sys.argv[1])
