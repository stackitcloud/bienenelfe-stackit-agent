# Deployment

Run operator commands from the repository root. The reference environment is Ubuntu 24.04 on a STACKIT `n2.28d.g2` instance in region `eu01`, with two L40S GPUs, approximately 100 GB RAM and a 256 GB boot volume. An availability-zone catalog entry does not guarantee free GPU capacity.

## Operator prerequisites

Install the STACKIT CLI, Python 3.12+, SSH, curl and tar. Keep the service-account JSON in the ignored `credentials-kolibri.json` with mode `0600`, or set `STACKIT_SERVICE_ACCOUNT_KEY_PATH` to an external path.

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r scripts/operations-requirements.txt
./scripts/install-tofu.sh
```

For an existing deployment, restore `.local/deployment.json`, Secrets Manager access and operator files using the [recovery guide](security.md#new-operator-machine). Do not provision replacement resources merely to obtain access to an existing installation.

## Foundation and active state

`infra/foundation/` manages Secrets Manager, the state bucket and a credential group. `infra/compute/` manages the application VM and networking. Both use the same private versioned bucket with separate state keys.

For a genuinely new project, the foundation must first be provisioned from a private bootstrap workspace with local state: copy `infra/foundation/main.tf` and its provider lock file there, authenticate with the project service account and apply that module. Keep the bootstrap state private. Record its outputs in `.local/deployment.json` using `infra/foundation/deployment.example.json` as the field template. Activate Object Storage for the project first.

Create technical Secrets Manager access and S3 credentials with `scripts/project-secrets.py bootstrap`, then enable versioning and encryption with `configure-bucket`. In that same private bootstrap workspace, add the foundation S3 backend configuration and run the authenticated `tofu init -migrate-state` to migrate its existing local state. Verify the remote state before archiving the local bootstrap copy. Normal checkouts then use `init`, without migration.

```bash
source scripts/env.sh
kolibri_auth
python3 scripts/project-secrets.py bootstrap
python3 scripts/project-secrets.py configure-bucket
tofu -chdir=infra/foundation init
```

The `tofu` shell function defaults to `infra/compute/` when invoked from the repository root. An explicit `-chdir` selects another module. It obtains credentials from Secrets Manager and supplies the private bucket at initialization. State object keys and resource addresses are independent of source-directory names. Distributed locking is disabled for this single-operator setup; do not run concurrent writers from different machines.

## Compute provisioning

```bash
./scripts/preflight.sh
# Review infra/compute/environment.auto.tfvars.json.
# Set web_domain to your hostname and select the intended access rules.
./scripts/deploy.sh eu01-3
# Apply only after reviewing the saved plan:
./scripts/deploy.sh eu01-3 --apply
./scripts/status.sh
```

Preflight checks quotas, the requested flavor, OS image and the operator's SSH source address. It creates private deployment variables and an SSH key when needed. Allocation is attempted in one AZ at a time; a failed allocation is not a reason to delete an existing working VM.

The compute module renders `scripts/install.sh` into cloud-init. It installs the GPU runtime, pinned llama.cpp implementation and Kolibri weights. It can resume after reboot. Changing this bootstrap content may produce a VM replacement plan; routine application updates use the separate deployment scripts.

## Application installation

Point the public DNS hostname at the VM. Set `WEB_DOMAIN` in the VM's private `/opt/kolibri/.env` before the first installation. Wait for initial GPU/model provisioning to complete, then run:

```bash
./scripts/configure-features.sh
./scripts/assistant-config.sh status
```

The installer transfers deployable sources, builds service images, downloads pinned model weights, starts Compose services and synchronizes managed UI profiles. The initial weights require substantial storage and download time. Run this during a maintenance window: media jobs stop during model updates.

Only HTTP/HTTPS are public application ports. SSH uses the configured operator address. Service APIs remain internal or loopback-bound. Personal WebUI accounts provide chat authentication; public registration is disabled. See [operations](operations.md) for account management and updates.
