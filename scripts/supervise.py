"""Start a Compose deployment and recover failed services without rebuilding images."""

import argparse
import fcntl
import json
from pathlib import Path
import subprocess
import time


def needs_recovery(containers, replicas):
    if replicas == 0:
        return False
    if len(containers) < replicas:
        return True
    for container in containers:
        state = container["State"]
        if state.get("Restarting"):
            continue
        if not state.get("Running") or state.get("Health", {}).get("Status") == "unhealthy":
            return True
    return False


def recovery_due(containers, replicas, record, now):
    if not needs_recovery(containers, replicas):
        record["failures"] = 0
        return False
    record["failures"] = record.get("failures", 0) + 1
    return record["failures"] >= 2 and now - record.get("attempted", 0) >= 600


def run(command, timeout=120):
    return subprocess.run(
        command, check=True, capture_output=True, text=True, timeout=timeout
    ).stdout


def supervise(role, action, root=Path("/opt/kolibri")):
    project = root / "deploy/media" if role == "media" else root
    compose = [
        "docker",
        "compose",
        "--project-directory",
        str(project),
        "--env-file",
        str(root / ".env"),
    ]
    compose += [
        "-f",
        str(root / ("deploy/media/compose.yaml" if role == "media" else "compose.yaml")),
    ]
    if action == "stop":
        run(compose + ["stop", "-t", "30"])
        return
    if (root / ".local/maintenance").exists():
        print("Maintenance mode: automatic start and recovery suspended", flush=True)
        return
    if action == "start":
        run(
            compose
            + ["up", "-d", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "600"],
            timeout=660,
        )
        print("Deployment started and healthy", flush=True)
        return
    config = json.loads(run(compose + ["config", "--format", "json"]))
    ids = run(compose + ["ps", "--all", "--quiet"]).split()
    containers = json.loads(run(["docker", "inspect", *ids])) if ids else []
    state_path = Path("/var/lib/kolibri") / ("recovery-" + role + ".json")
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    now = time.time()
    for name, spec in config["services"].items():
        if spec.get("profiles"):
            continue
        replicas = spec.get("scale", spec.get("deploy", {}).get("replicas", 1))
        selected = [
            c
            for c in containers
            if c["Config"].get("Labels", {}).get("com.docker.compose.service") == name
        ]
        record = state.setdefault(name, {})
        if recovery_due(selected, replicas, record, now):
            record.update(attempted=now, failures=0)
            print("Recovering service: " + name, flush=True)
            try:
                # Recreate also restores GPU device access; a process restart may not.
                run(
                    compose
                    + [
                        "up",
                        "-d",
                        "--no-build",
                        "--pull",
                        "never",
                        "--no-deps",
                        "--force-recreate",
                        name,
                    ]
                )
            except (subprocess.SubprocessError, OSError) as exc:
                print("Recovery failed for " + name + ": " + type(exc).__name__, flush=True)
    temp = state_path.with_suffix(".tmp")
    temp.write_text(json.dumps(state))
    temp.replace(state_path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=("application", "media"))
    parser.add_argument("action", choices=("start", "check", "stop"))
    args = parser.parse_args()
    with Path("/run/kolibri-supervisor.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | (fcntl.LOCK_NB if args.action == "check" else 0))
        except BlockingIOError:
            return
        supervise(args.role, args.action)


if __name__ == "__main__":
    main()
