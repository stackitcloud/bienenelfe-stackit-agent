"""Operator CLI: check/apply/status/versions/rollback without rebuilding images."""

import argparse, hashlib, io, json, re, subprocess, tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def ssh(command, data=None):
    return subprocess.run(
        [str(ROOT / "scripts/ssh.sh"), command],
        cwd=ROOT,
        input=data,
        capture_output=True,
        check=True,
    ).stdout.decode()


def bundle():
    root = ROOT / "assistant"
    files = sorted(
        [
            *root.glob("*.yaml"),
            *root.glob("profiles/*.yaml"),
            *root.glob("prompts/*.md"),
            *root.glob("plugins/**/*.yaml"),
            *root.glob("plugins/**/*.md"),
        ]
    )
    digest = hashlib.sha256()
    output = io.BytesIO()
    if not (root / "assistant.yaml").exists():
        raise ValueError("assistant/assistant.yaml is missing")
    with tarfile.open(fileobj=output, mode="w:gz") as tar:
        for file in files:
            if file.is_symlink() or not file.resolve().is_relative_to(root.resolve()):
                raise ValueError("Symlinks are not allowed in configuration bundles")
            name = file.relative_to(root).as_posix()
            data = file.read_bytes()
            digest.update(name.encode() + b"\0" + data + b"\0")
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(data))
    return digest.hexdigest(), output.getvalue()


def stage():
    revision, data = bundle()
    path = "/opt/kolibri/assistant/staging/" + revision
    ssh("sudo mkdir -p " + path + " && sudo tar -xzf - -C " + path, data)
    checked = json.loads(
        ssh(
            "cd /opt/kolibri && sudo docker compose exec -T knowledge python /app/runtime_config.py check /config/staging/"
            + revision
            + " --online"
        )
    )
    if checked["version"] != revision:
        raise ValueError("Uploaded configuration does not match local files")
    release = "/opt/kolibri/assistant/releases/" + revision
    ssh(
        "sudo mkdir -p /opt/kolibri/assistant/releases && if ! sudo test -d "
        + release
        + "; then sudo mv "
        + path
        + " "
        + release
        + "; fi"
    )
    return revision, checked


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["check", "apply", "status", "versions", "rollback"])
    parser.add_argument("revision", nargs="?")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.command in ("check", "apply"):
        revision, checked = stage()
        print("Validated:", revision)
        print("Profiles:", ", ".join(p["id"] for p in checked["profiles"]))
        if args.command == "apply":
            print(
                ssh("sudo python3 /opt/kolibri/scripts/activate-assistant.py " + revision), end=""
            )
    elif args.command == "status":
        status = json.loads(ssh("sudo python3 /opt/kolibri/scripts/activate-assistant.py status"))
        if args.json:
            print(json.dumps(status, ensure_ascii=False, indent=2))
        else:
            print("Revision:", status["version"])
            print("Backend:", status["backend_model"])
            print(
                "Profiles:", ", ".join(p["id"] + " (" + p["mode"] + ")" for p in status["profiles"])
            )
            for plugin in status["plugins"]:
                print(
                    ("ON " if plugin["active_profiles"] else "OFF")
                    + " "
                    + plugin["id"]
                    + " ["
                    + plugin["kind"]
                    + "]"
                )
            print("Reload error:", status.get("last_reload_error") or "none")
    elif args.command == "versions":
        print(
            ssh(
                "sudo find /opt/kolibri/assistant/releases -mindepth 1 -maxdepth 1 -type d -printf '%f\\n'"
            ),
            end="",
        )
    else:
        if not args.revision or not re.fullmatch(r"[a-f0-9]{64}", args.revision):
            raise ValueError("rollback needs a complete revision from versions")
        print(
            ssh("sudo python3 /opt/kolibri/scripts/activate-assistant.py " + args.revision), end=""
        )


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        if exc.stdout:
            print(exc.stdout.decode(), end="")
        if exc.stderr:
            print(exc.stderr.decode(), end="")
        raise SystemExit(exc.returncode)
