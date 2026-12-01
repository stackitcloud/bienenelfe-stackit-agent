#!/usr/bin/env bash
# Run as root inside /opt/kolibri. Models are public and revision-pinned.
set -euo pipefail
[[ $EUID == 0 ]] || { echo 'Run as root.' >&2; exit 1; }
cd /opt/kolibri
umask 077
python3 - <<'PY'
from pathlib import Path
import secrets
p=Path('.secrets/media.env')
if not p.exists():
 values=dict(line.split('=',1) for line in Path('.secrets/knowledge.env').read_text().splitlines() if '=' in line)
 p.write_text('SERVICE_TOKEN='+values['SERVICE_TOKEN']+'\nMEDIA_SIGNING_KEY='+secrets.token_urlsafe(48)+'\n')
p.chmod(0o600)
PY
docker compose build media
docker compose stop -t 20 media
docker volume create kolibri_media_models >/dev/null
docker run --rm --name kolibri-media-download -e HF_HUB_OFFLINE=0 -v kolibri_media_models:/models --entrypoint python kolibri-media /app/download.py
docker compose up -d --no-deps --wait --wait-timeout 120 media
