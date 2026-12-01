#!/usr/bin/env bash
# Package already verified local binaries. No credentials are read or copied.
set -euo pipefail
source "$(dirname -- "$0")/env.sh"
cd "$KOLIBRI_ROOT"
plugin=infra/compute/.terraform/providers/registry.opentofu.org/stackitcloud/stackit/0.123.0/linux_amd64/terraform-provider-stackit_v0.123.0
[[ -x .tools/tofu && -x "$plugin" ]] || { echo 'Run scripts/install-tofu.sh and tofu init first.' >&2; exit 1; }
mkdir -p services/validator/plugins/registry.opentofu.org/stackitcloud/stackit/0.123.0/linux_amd64
cp .tools/tofu services/validator/tofu
cp "$plugin" services/validator/plugins/registry.opentofu.org/stackitcloud/stackit/0.123.0/linux_amd64/
tofu providers schema -json > services/knowledge/provider-schema.json
cp services/knowledge/provider-schema.json services/validator/provider-schema.json
sha256sum services/validator/tofu "$plugin" > services/validator/binaries.sha256

