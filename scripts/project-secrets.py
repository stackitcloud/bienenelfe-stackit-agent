#!/usr/bin/env python3
"""Project secret backup/restore and credential injection; never prints secret values."""

import argparse, base64, json, os, pathlib, shlex, subprocess, sys
import requests

ROOT = pathlib.Path(__file__).resolve().parents[1]
CONFIG = ROOT / ".local/deployment.json"
BOOTSTRAP = ROOT / ".local/secrets-manager-user.json"


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as out:
        json.dump(data, out, indent=2)
    path.chmod(0o600)


def cli(*args):
    result = subprocess.run(
        [
            "stackit",
            *args,
            "--project-id",
            cfg["project_id"],
            "--output-format",
            "json",
            "--assume-yes",
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise RuntimeError("STACKIT CLI operation failed: " + " ".join(args[:3]))
    return json.loads(result.stdout)


def login():
    user = json.loads(BOOTSTRAP.read_text())
    r = requests.post(
        cfg["vault_url"] + "/v1/auth/userpass/login/" + user["username"],
        json={"password": user["password"]},
        timeout=30,
    )
    r.raise_for_status()
    session = requests.Session()
    session.headers["X-Vault-Token"] = r.json()["auth"]["client_token"]
    return session


def vault(method, path, data=None):
    r = session.request(
        method,
        cfg["vault_url"] + "/v1/" + cfg["secrets_manager_id"] + "/data/kolibri/" + path,
        json=data,
        timeout=30,
    )
    r.raise_for_status()
    return r.json()


def put(path, data):
    vault("POST", path, {"data": data})
    if get(path) != data:
        raise RuntimeError("Secret read-back mismatch: " + path)
    print("Verified secret: kolibri/" + path)


def get(path):
    return vault("GET", path)["data"]["data"]


def s3():
    import boto3
    from botocore.config import Config

    key = get("infrastructure/s3")
    return boto3.client(
        "s3",
        endpoint_url=cfg["s3_endpoint"],
        region_name="eu01",
        aws_access_key_id=key["accessKey"],
        aws_secret_access_key=key["secretAccessKey"],
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        ),
    )


def remote(command):
    # Fixed IP also works before the remote backend has been initialized.
    return subprocess.check_output(
        [
            "ssh",
            "-F",
            "/dev/null",
            "-i",
            str(ROOT / ".local/id_ed25519"),
            "-o",
            "IdentitiesOnly=yes",
            "-o",
            "StrictHostKeyChecking=yes",
            "-o",
            "UserKnownHostsFile=" + str(ROOT / ".local/known_hosts"),
            "ubuntu@" + cfg["server_ip"],
            command,
        ]
    )


LOCAL_FILES = [
    ".local/deployment.json",
    ".local/media-deployment.json",
    "credentials-kolibri.json",
    ".local/id_ed25519",
    ".local/id_ed25519.pub",
    ".local/known_hosts",
    ".local/webui-admin.json",
    ".local/web-auth.json",
    ".local/web-password.hash",
    ".local/users.caddy",
    "infra/compute/environment.auto.tfvars.json",
]
OPTIONAL_LOCAL_FILES = [".local/huggingface.token"]
REMOTE_FILES = [
    ".env",
    ".secrets/admin.json",
    ".secrets/knowledge.env",
    ".secrets/webui.env",
    ".secrets/media.env",
    ".secrets/users.caddy",
    ".secrets/search-settings.yml",
]


def secret_file_key(name):
    aliases = {
        "infra/compute/environment.auto.tfvars.json": "environment.auto.tfvars.json",
        ".secrets/search-settings.yml": "searxng-settings.yml",
    }
    return aliases.get(name, name).replace(".local/", "").replace(".secrets/", "")


def restore_operator_files():
    for name in LOCAL_FILES + OPTIONAL_LOCAL_FILES:
        p = ROOT / name
        if p.exists():
            continue  # Never overwrite existing local credentials implicitly.
        try:
            data = get("operator/" + secret_file_key(name))
        except requests.HTTPError as exc:
            if name in OPTIONAL_LOCAL_FILES and exc.response.status_code == 404:
                continue
            raise
        content = base64.b64decode(data["content_b64"], validate=True)
        p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as out:
            out.write(content)
        print("Restored: " + name)


def backup_files():
    for name in LOCAL_FILES + OPTIONAL_LOCAL_FILES:
        p = ROOT / name
        if p.exists():
            put(
                "operator/" + secret_file_key(name),
                {"content_b64": base64.b64encode(p.read_bytes()).decode()},
            )
    code = (
        'import pathlib,json,base64; p=pathlib.Path("/opt/kolibri"); names='
        + repr(REMOTE_FILES)
        + "; print(json.dumps({n:base64.b64encode((p/n).read_bytes()).decode() for n in names if (p/n).is_file()}))"
    )
    files = json.loads(remote("sudo python3 -c " + shlex.quote(code)))
    for name, content in files.items():
        put("runtime/" + secret_file_key(name), {"content_b64": content})
    media_config = ROOT / ".local/media-deployment.json"
    if media_config.exists():
        code = 'import pathlib,json,base64; p=pathlib.Path("/opt/kolibri"); print(json.dumps({n:base64.b64encode((p/n).read_bytes()).decode() for n in [".env",".secrets/media.env"]}))'
        files = json.loads(
            subprocess.check_output(
                ["bash", str(ROOT / "scripts/ssh-media.sh"), "sudo python3 -c " + shlex.quote(code)]
            )
        )
        for name, content in files.items():
            put("media-runtime/" + secret_file_key(name), {"content_b64": content})
    # ACME account and TLS private keys are runtime-managed; capture a recovery snapshot.
    code = 'import pathlib,json,base64; p=pathlib.Path("/var/lib/docker/volumes/kolibri_caddy_data/_data"); print(json.dumps({str(f.relative_to(p)):base64.b64encode(f.read_bytes()).decode() for f in p.rglob("*") if f.is_file() and f.suffix in (".key",".json",".crt")}))'
    files = json.loads(remote("sudo python3 -c " + shlex.quote(code)))
    for name, content in files.items():
        put("caddy/" + name, {"content_b64": content})
    save(
        ROOT / ".local/secret-inventory.json",
        {
            "local": LOCAL_FILES + OPTIONAL_LOCAL_FILES,
            "caddy": list(files),
            "runtime_config": REMOTE_FILES,
        },
    )


def backup_states():
    """Snapshot the authoritative S3 objects; never upload stale local state."""
    import hashlib, uuid

    client = s3()
    bucket = cfg["state_bucket"]
    snapshot = uuid.uuid4().hex
    for key in ["kolibri/terraform.tfstate", "foundation/terraform.tfstate"]:
        source = client.get_object(Bucket=bucket, Key=key)
        data = source["Body"].read()
        state = json.loads(data)
        if not state.get("lineage") or not isinstance(state.get("resources"), list):
            raise RuntimeError("Invalid remote state: " + key)
        destination = "snapshots/" + snapshot + "/" + key
        metadata = {"sha256": hashlib.sha256(data).hexdigest()}
        if source.get("VersionId"):
            metadata["source-version"] = source["VersionId"]
        result = client.put_object(
            Bucket=bucket,
            Key=destination,
            Body=data,
            ServerSideEncryption="AES256",
            Metadata=metadata,
        )
        recovered = client.get_object(
            Bucket=bucket, Key=destination, VersionId=result["VersionId"]
        )["Body"].read()
        if recovered != data:
            raise RuntimeError("State snapshot verification failed")
        print("Verified state snapshot: " + destination)


def backend_environment():
    key = get("infrastructure/s3")
    env = os.environ.copy()
    # Do not mix a session token from an unrelated AWS session with these keys.
    env.pop("AWS_SESSION_TOKEN", None)
    env.pop("AWS_SECURITY_TOKEN", None)
    env.update(
        AWS_ACCESS_KEY_ID=key["accessKey"],
        AWS_SECRET_ACCESS_KEY=key["secretAccessKey"],
        AWS_EC2_METADATA_DISABLED="true",
    )
    env.setdefault("TF_VAR_project_id", cfg["project_id"])
    return env


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument(
    "action",
    choices=[
        "bootstrap",
        "backup",
        "restore-operator",
        "restore-runtime",
        "restore-media-runtime",
        "verify",
        "configure-bucket",
        "backup-state",
        "restore-state",
        "state-run",
        "exec",
    ],
)
parser.add_argument("command", nargs=argparse.REMAINDER)
args = parser.parse_args()
os.umask(0o077)
cfg = json.loads(CONFIG.read_text())
try:
    if args.action == "bootstrap" and not BOOTSTRAP.exists():
        user = cli(
            "secrets-manager",
            "user",
            "create",
            "--instance-id",
            cfg["secrets_manager_id"],
            "--description",
            "Kolibri operator backup and recovery",
            "--write",
        )
        save(BOOTSTRAP, user)
        print("Saved Secrets Manager bootstrap credential locally (0600).")
    session = login()
    if args.action == "bootstrap":
        put("infrastructure/secrets-manager-user", json.loads(BOOTSTRAP.read_text()))
        pending = ROOT / ".local/s3-credential.json"
        try:
            get("infrastructure/s3")
        except requests.HTTPError as exc:
            if exc.response.status_code != 404:
                raise
            if not pending.exists():
                key = cli(
                    "object-storage",
                    "credentials",
                    "create",
                    "--credentials-group-id",
                    cfg["state_credentials_group_id"],
                    "--region",
                    "eu01",
                )
                save(pending, key)
            put("infrastructure/s3", json.loads(pending.read_text()))
        if pending.exists():
            pending.unlink()  # Only after a verified Vault read-back.
    elif args.action == "backup":
        backup_files()
    elif args.action == "restore-operator":
        restore_operator_files()
    elif args.action in ("restore-runtime", "restore-media-runtime"):
        # Deliberately restores into a private local directory, not over running services.
        media_restore = args.action == "restore-media-runtime"
        target = ROOT / (
            ".local/media-runtime-restore" if media_restore else ".local/runtime-restore"
        )
        for name in [".env", ".secrets/media.env"] if media_restore else REMOTE_FILES:
            data = get(("media-runtime/" if media_restore else "runtime/") + secret_file_key(name))
            p = target / name
            p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with p.open("xb") as out:
                out.write(base64.b64decode(data["content_b64"]))
            p.chmod(0o600)
        print(
            "Restored runtime configuration into "
            + str(target.relative_to(ROOT))
            + "; review before deployment."
        )
    elif args.action == "backup-state":
        backup_states()
    elif args.action == "restore-state":
        client = s3()
        # Optional historical recovery: restore-state KEY VERSION_ID.
        items = [("kolibri/terraform.tfstate", None), ("foundation/terraform.tfstate", None)]
        if args.command:
            if len(args.command) != 2 or args.command[0] not in [x[0] for x in items]:
                raise RuntimeError("Use restore-state [KEY VERSION_ID]")
            items = [tuple(args.command)]
        for key, version in items:
            kwargs = {"Bucket": cfg["state_bucket"], "Key": key}
            if version:
                kwargs["VersionId"] = version
            response = client.get_object(**kwargs)
            data = response["Body"].read()
            state = json.loads(data)
            assert state.get("lineage") and isinstance(state.get("resources"), list)
            path = ROOT / ".local/state-restore" / key
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with path.open("xb") as out:
                out.write(data)
            path.chmod(0o600)
            print("Restored state for review: " + str(path.relative_to(ROOT)))
    elif args.action == "state-run":
        import fcntl

        cmd = args.command
        if cmd and cmd[0] == "--":
            cmd = cmd[1:]
        if not cmd:
            raise RuntimeError("state-run requires a command")
        if "init" in cmd[1:]:
            cmd.append("-backend-config=bucket=" + cfg["state_bucket"])
        with (ROOT / ".local/opentofu.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            env = backend_environment()
            session.post(
                cfg["vault_url"] + "/v1/auth/token/revoke-self", timeout=15
            ).raise_for_status()
            # OpenTofu reads and writes the active versioned S3 state directly.
            result = subprocess.run(cmd, env=env)
        sys.exit(result.returncode)
    elif args.action == "configure-bucket":
        client = s3()
        bucket = cfg["state_bucket"]
        client.put_bucket_versioning(Bucket=bucket, VersioningConfiguration={"Status": "Enabled"})
        client.put_bucket_encryption(
            Bucket=bucket,
            ServerSideEncryptionConfiguration={
                "Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]
            },
        )
        print("Configured bucket versioning and AES256 default encryption.")
    elif args.action == "verify":
        client = s3()
        bucket = cfg["state_bucket"]
        assert client.get_bucket_versioning(Bucket=bucket)["Status"] == "Enabled"
        acl = client.get_bucket_acl(Bucket=bucket)
        assert not any(
            g["Grantee"].get("URI", "").endswith(("/AllUsers", "/AuthenticatedUsers"))
            for g in acl["Grants"]
        )
        for key in ["kolibri/terraform.tfstate", "foundation/terraform.tfstate"]:
            obj = client.get_object(Bucket=bucket, Key=key)
            state = json.loads(obj["Body"].read())
            print(
                json.dumps(
                    {
                        "key": key,
                        "serial": state["serial"],
                        "lineage": state["lineage"],
                        "resources": len(state["resources"]),
                        "version_id": obj.get("VersionId"),
                        "encryption": obj.get("ServerSideEncryption"),
                    }
                )
            )
        print("Bucket versioning and private ACL verified.")
    elif args.action == "exec":
        cmd = args.command
        if cmd and cmd[0] == "--":
            cmd = cmd[1:]
        if not cmd:
            raise RuntimeError("exec requires a command")
        env = backend_environment()
        session.post(cfg["vault_url"] + "/v1/auth/token/revoke-self", timeout=15)
        os.execvpe(cmd[0], cmd, env)
    session.post(cfg["vault_url"] + "/v1/auth/token/revoke-self", timeout=15).raise_for_status()
except Exception as exc:
    # HTTP response bodies, command output and credentials must not reach logs.
    detail = (
        str(exc)
        if isinstance(exc, RuntimeError)
        else "Check connectivity, credentials and permissions; secret values suppressed."
    )
    print("Operation failed (" + type(exc).__name__ + "): " + detail, file=sys.stderr)
    sys.exit(1)
