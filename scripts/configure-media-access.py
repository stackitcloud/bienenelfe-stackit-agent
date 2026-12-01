#!/usr/bin/env python3
"""Copy media credentials over SSH without displaying them or forwarding SSH keys.

Run after provisioning the media VM. The existing signing key is retained so
previously issued artifact links continue to work after data migration.
"""

import base64
import json
from pathlib import Path
import shlex
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def main():
    outputs = json.loads(
        subprocess.check_output(
            ["bash", "-c", "source scripts/env.sh; tofu output -json"], cwd=ROOT
        )
    )
    media = {
        "server_id": outputs["media_server_id"]["value"],
        "private_ip": outputs["media_private_ip"]["value"],
    }
    if not media["server_id"] or not media["private_ip"]:
        raise SystemExit("Provision the media worker before configuring access.")
    path = ROOT / ".local/media-deployment.json"
    path.write_text(json.dumps(media, indent=2) + "\n")
    path.chmod(0o600)
    source = "import json,pathlib; p=pathlib.Path('/opt/kolibri'); e=dict(x.split('=',1) for x in (p/'.env').read_text().splitlines() if '=' in x); print(json.dumps({'domain':e['WEB_DOMAIN'],'credentials':(p/'.secrets/media.env').read_text()}))"
    values = json.loads(
        subprocess.check_output(
            ["bash", str(ROOT / "scripts/ssh.sh"), "sudo python3 -c " + shlex.quote(source)]
        )
    )
    files = {
        ".env": "WEB_DOMAIN=" + values["domain"] + "\nMEDIA_BIND_IP=" + media["private_ip"] + "\n",
        ".secrets/media.env": values["credentials"],
    }
    encoded = {name: base64.b64encode(value.encode()).decode() for name, value in files.items()}
    script = """import base64,json,os,pathlib
os.umask(0o077)
root=pathlib.Path('/opt/kolibri')
files=json.loads(input())
for name,value in files.items():
 p=root/name; data=base64.b64decode(value)
 if p.exists() and p.read_bytes()!=data:
  raise SystemExit('Existing media configuration differs; review before replacing it.')
 p.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
 p.write_bytes(data); p.chmod(0o600)
"""
    subprocess.run(
        ["bash", str(ROOT / "scripts/ssh-media.sh"), "sudo python3 -c " + shlex.quote(script)],
        input=json.dumps(encoded).encode(),
        check=True,
    )
    print("Media runtime configuration installed privately; signing key preserved.")


if __name__ == "__main__":
    main()
