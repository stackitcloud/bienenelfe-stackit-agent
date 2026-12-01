#!/usr/bin/env bash
set -euo pipefail
umask 077
source "$(dirname -- "$0")/env.sh"
cd "$KOLIBRI_ROOT"
az=${1:?Usage: scripts/deploy.sh eu01-1 [--apply]}
[[ "$az" =~ ^eu01-[123]$ ]] || { echo 'Use an actual single AZ from preflight.' >&2; exit 2; }
[[ -f infra/compute/environment.auto.tfvars.json ]] || { echo 'Run scripts/preflight.sh first.' >&2; exit 2; }
mkdir -p .local
tofu init -input=false
tofu validate
tofu plan -input=false -var="availability_zone=$az" -out="$KOLIBRI_ROOT/.local/deploy.tfplan"
if [[ ${2:-} == --apply ]]; then
  # A saved plan binds apply to the reviewed configuration. One AZ per call.
  tofu apply -input=false "$KOLIBRI_ROOT/.local/deploy.tfplan" 2>&1 | tee ".local/apply-$az.log"
  tofu output -json > .local/outputs.json
else
  echo "Plan saved. Provision with: scripts/deploy.sh $az --apply"
fi
