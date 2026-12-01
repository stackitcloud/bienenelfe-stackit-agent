#!/usr/bin/env bash
set -euo pipefail
source "$(dirname -- "$0")/env.sh"
cd "$KOLIBRI_ROOT"
az=${1:?Usage: scripts/destroy.sh eu01-1}
[[ "$az" =~ ^eu01-[123]$ ]] || exit 2
# OpenTofu presents the destruction plan and asks for confirmation.
tofu destroy -input=true -var="availability_zone=$az"
