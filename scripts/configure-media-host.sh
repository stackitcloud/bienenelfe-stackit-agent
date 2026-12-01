#!/usr/bin/env bash
# Install the dedicated worker after its private .env and media.env are restored.
set -euo pipefail
source "$(dirname -- "$0")/env.sh"
cd "$KOLIBRI_ROOT"
tar --exclude=__pycache__ --exclude='*.pyc' -czf - services/media deploy/media | \
  bash scripts/ssh-media.sh 'sudo mkdir -p /opt/kolibri; sudo tar -xzf - -C /opt/kolibri'
bash scripts/ssh-media.sh 'cd /opt/kolibri && sudo bash -s' <<'REMOTE'
set -euo pipefail
[[ -f /var/lib/kolibri/media-host-ready ]]
[[ -f .env && -f .secrets/media.env ]]
compose=(docker compose --env-file .env -f deploy/media/compose.yaml)
"${compose[@]}" config --quiet
"${compose[@]}" build media
"${compose[@]}" stop -t 30 media
docker volume create kolibri_media_models >/dev/null
docker run --rm --name kolibri-media-download -e HF_HUB_OFFLINE=0 -e MEDIA_CONFIG=/app/models.quality.yaml -v kolibri_media_models:/models --entrypoint python kolibri-media:quality /app/download.py
"${compose[@]}" up -d --wait --wait-timeout 180
REMOTE
