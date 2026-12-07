#!/usr/bin/env bash
set -euo pipefail
source "$(dirname -- "$0")/env.sh"
cd "$KOLIBRI_ROOT"
ip=$(tofu output -raw public_ip)
exec ssh -F /dev/null -i .local/id_ed25519 -o IdentitiesOnly=yes \
  -o UserKnownHostsFile=.local/known_hosts -o StrictHostKeyChecking=accept-new \
  -o ConnectTimeout=10 "ubuntu@$ip" "$@"
