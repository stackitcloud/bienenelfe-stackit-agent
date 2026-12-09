#!/usr/bin/env bash
# Upload only deployable source files; never credentials or OpenTofu state.
set -euo pipefail
source "$(dirname -- "$0")/env.sh"
cd "$KOLIBRI_ROOT"
"$KOLIBRI_ROOT/scripts/prepare-validator.sh"
tar --exclude=__pycache__ --exclude='*.pyc' -czf - .dockerignore services/contracts compose.yaml deploy services/knowledge services/documents services/media services/semantic services/validator assistant \
  scripts/install-features.sh scripts/configure-media.sh scripts/bootstrap-webui.py scripts/activate-assistant.py scripts/supervise.py scripts/install-supervision.sh | \
  "${KOLIBRI_ROOT}/scripts/ssh.sh" \
  'sudo tar -xzf - -C /opt/kolibri; sudo bash /opt/kolibri/scripts/install-features.sh'

"$KOLIBRI_ROOT/scripts/assistant-config.sh" apply
