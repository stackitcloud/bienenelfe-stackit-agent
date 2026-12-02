#!/usr/bin/env bash
# Install the dedicated worker after its private .env and media.env are restored.
set -euo pipefail
source "$(dirname -- "$0")/env.sh"
cd "$KOLIBRI_ROOT"
download_token=''
cleanup_token() {
  if [[ -n "$download_token" ]]; then
    bash scripts/ssh-media.sh "sudo rm -f -- '$download_token'"
  fi
}
trap cleanup_token EXIT
if [[ -f .local/huggingface.token ]]; then
  chmod 600 .local/huggingface.token
  download_token=$(bash scripts/ssh-media.sh 'sudo mktemp /run/kolibri-hf-token.XXXXXXXX')
  [[ "$download_token" =~ ^/run/kolibri-hf-token\.[a-zA-Z0-9]+$ ]]
  bash scripts/ssh-media.sh "sudo tee '$download_token' >/dev/null" < .local/huggingface.token
fi
tar --exclude=__pycache__ --exclude='*.pyc' -czf - .dockerignore services/contracts services/media deploy/media scripts/supervise.py scripts/install-supervision.sh | \
  bash scripts/ssh-media.sh 'sudo mkdir -p /opt/kolibri; sudo tar -xzf - -C /opt/kolibri'
bash scripts/ssh-media.sh "cd /opt/kolibri && sudo bash -s -- '$download_token'" <<'REMOTE'
set -euo pipefail
download_token=$1
trap '[[ -z "$download_token" ]] || rm -f -- "$download_token"' EXIT
token_options=()
if [[ -n "$download_token" ]]; then
  token_options=(--mount "type=bind,src=$download_token,dst=/run/secrets/hf-token,readonly" -e HF_TOKEN_PATH=/run/secrets/hf-token)
fi
[[ -f /var/lib/kolibri/media-host-ready ]]
[[ -f .env && -f .secrets/media.env ]]
compose=(docker compose --env-file .env -f deploy/media/compose.yaml)
"${compose[@]}" config --quiet
"${compose[@]}" build media
"${compose[@]}" stop -t 30 media
docker volume create kolibri_media_models >/dev/null
docker run --rm --name kolibri-media-download "${token_options[@]}" -e HF_HUB_OFFLINE=0 -e MEDIA_CONFIG=/app/models.quality.yaml -v kolibri_media_models:/models --entrypoint python kolibri-media:quality /app/download.py
"${compose[@]}" up -d --wait --wait-timeout 180
bash scripts/install-supervision.sh media
REMOTE
