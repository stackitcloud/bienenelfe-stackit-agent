#!/usr/bin/env bash
# Source this file; credentials stay local and are never passed to the VM.
KOLIBRI_ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
export STACKIT_SERVICE_ACCOUNT_KEY_PATH="${STACKIT_SERVICE_ACCOUNT_KEY_PATH:-$KOLIBRI_ROOT/credentials-kolibri.json}"
export PATH="$KOLIBRI_ROOT/.tools:$PATH"
export TF_IN_AUTOMATION=1
export TF_INPUT=0
kolibri_auth() {
  STACKIT_ACCESS_TOKEN=$(stackit auth activate-service-account \
    --service-account-key-path "$STACKIT_SERVICE_ACCOUNT_KEY_PATH" --only-print-access-token)
  export STACKIT_ACCESS_TOKEN
}

# Load S3 backend credentials from Secrets Manager into the child environment.
# Local calls are serialized; remote state locking is explicitly disabled for
# this single-operator project. Bucket versioning preserves previous states.
if [[ -f "$KOLIBRI_ROOT/.local/deployment.json" ]]; then
  export STACKIT_PROJECT_ID="${STACKIT_PROJECT_ID:-$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["project_id"])' "$KOLIBRI_ROOT/.local/deployment.json")}"
  export TF_VAR_project_id="${TF_VAR_project_id:-$STACKIT_PROJECT_ID}"
fi

tofu() {
  local tofu_binary
  local -a tofu_args=("$@")
  tofu_binary=$(type -P tofu)
  if [[ ${tofu_args[0]:-} != -chdir=* && "$PWD" == "$KOLIBRI_ROOT" ]]; then
    tofu_args=("-chdir=$KOLIBRI_ROOT/infra/compute" "${tofu_args[@]}")
  fi
  if [[ -f "$KOLIBRI_ROOT/.local/deployment.json" ]]; then
    python3 "$KOLIBRI_ROOT/scripts/project-secrets.py" state-run -- "$tofu_binary" "${tofu_args[@]}"
  else
    "$tofu_binary" "${tofu_args[@]}"
  fi
}
