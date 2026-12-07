#!/usr/bin/env bash
# Reach the private media host through the application server without key forwarding.
set -euo pipefail
source "$(dirname -- "$0")/env.sh"
cd "$KOLIBRI_ROOT"
ip=$(tofu output -raw media_private_ip)
jump=$(tofu output -raw public_ip)
[[ $ip =~ ^[0-9.]+$ && $jump =~ ^[0-9.]+$ ]] || { echo 'Media host is not provisioned.' >&2; exit 1; }
common=(-F /dev/null -i "$KOLIBRI_ROOT/.local/id_ed25519" -o IdentitiesOnly=yes -o "UserKnownHostsFile=$KOLIBRI_ROOT/.local/known_hosts" -o StrictHostKeyChecking=accept-new -o ConnectTimeout=10 -o ServerAliveInterval=15 -o ServerAliveCountMax=3)
printf -v proxy '%q ' ssh "${common[@]}" -W '%h:%p' "ubuntu@$jump"
exec ssh "${common[@]}" -o "ProxyCommand=$proxy" "ubuntu@$ip" "$@"
