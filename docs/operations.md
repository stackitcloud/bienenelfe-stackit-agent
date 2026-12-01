# Operations

## Routine commands

Run these from the operator checkout:

```bash
./scripts/assistant-config.sh status
./scripts/ssh.sh 'cd /opt/kolibri && sudo docker compose ps'
./scripts/ssh.sh 'cd /opt/kolibri && sudo docker compose logs --tail 50 knowledge'
```

Do not print `.env`, private configuration, credentials or entire application databases into issue reports. Capture only the affected request's diagnostics and redact identifying values.

## Configuration and application updates

For profile, prompt or plugin changes, edit `assistant/`, then run:

```bash
./scripts/assistant-config.sh check
./scripts/assistant-config.sh apply
```

Each request keeps one configuration snapshot. Activation checks the bundle and synchronizes managed UI profiles. Reload an open browser after changing profile capabilities.

For service code, deployment configuration or model changes:

```bash
make check
./scripts/configure-features.sh
```

This path can restart services and terminate active media jobs. Schedule updates accordingly. `services/media/models.yaml` controls actual media model revisions; changing a plugin's description or model label alone does not install weights. `scripts/prepare-validator.sh` copies the pinned OpenTofu/provider binaries from the initialized compute module into the validator build context.

## Accounts and access

For SSH from another workstation, add its public IPv4 address as a `/32` entry in `ssh_additional_allowed_cidrs` in the ignored compute variables, then review and apply the OpenTofu plan. The primary operator rule remains managed by `ssh_allowed_cidr`; preflight refreshes that rule without removing additional clients. Only TCP 22 is opened for each additional address. The media worker continues to accept SSH only from the application server's private NIC.

For a Mac or another OpenSSH client, adapt these placeholder hostnames in `~/.ssh/config`:

```sshconfig
Host kolibri
    HostName kolibri.example.com
    User ubuntu
    IdentityFile ~/.ssh/id_kolibri
    IdentitiesOnly yes

Host kolibri-media
    HostName kolibri-media.example.com
    User ubuntu
    IdentityFile ~/.ssh/id_kolibri
    IdentitiesOnly yes
    ProxyJump kolibri
```

Connect with `ssh kolibri` or `ssh kolibri-media`. The key must be authorized for `ubuntu` on each destination. ProxyJump opens a second SSH connection through the application host; the private key stays on the client and agent forwarding is unnecessary. The public source address must still match an allowed `/32` if the workstation changes networks or VPNs. The media hostname resolves to a private address and does not provide direct Internet access.

Bootstrap credentials are in `/opt/kolibri/.secrets/admin.json`, readable only by the operator. Create colleagues under **Administration → Users**, normally with the User role. Change passwords through WebUI. If the bootstrap administrator password changes, update the private bootstrap record before running `scripts/bootstrap-webui.py`; the script does not reset existing passwords.

WebUI's managed model profiles are application configuration, not separate fine-tuned weights. Native WebUI web/image generation switches remain disabled where the application uses its own adapters. Image uploads are enabled through the managed profile's vision capability.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Service unavailable | Compose health, startup logs, DNS and TLS |
| Slow first media request | Weight loading, disk I/O, GPU memory and queue state |
| Missing source information | Source synchronization status, selected plugin and retrieval trace |
| Unsupported image upload | Select STACKIT Assistant, reload the browser, check format/size limits |
| No progress in an API client | Enable streaming; non-streaming requests return only the final response |
| Invalid configuration | `assistant-config.sh check` and the last reload error |
| Infrastructure plan changes unexpectedly | Correct module/backend, private variables and cloud-init content |

Do not infer model quality from a healthy HTTP endpoint or a successful tool call. Use the [quality workflow](quality.md) to reproduce an answer problem.

## Rollback and recovery

```bash
./scripts/assistant-config.sh versions
./scripts/assistant-config.sh rollback CONFIG_SHA256
```

Configuration rollback reactivates a stored bundle. For application rollback, retain the previous deployment sources and container images before an update, restore the matching Compose configuration and images, then check health and a representative request. Do not mix a new plugin protocol with an older service that cannot load it.

Credential/state recovery is described in [security](security.md). An old OpenTofu state is not an infrastructure rollback. Application volumes require their own backup and restore plan; the Secrets Manager backup does not export chats or upload databases.

## Storage performance checks

The reference application boot disk and dedicated media disk use `storage_premium_perf6`. Performance-class changes run in place through the IaaS API, as described in [deployment](deployment.md#changing-storage-performance-without-replacing-servers). The application upgrade was verified without a server replacement or reboot; a 512 MiB direct read measured approximately 208 MB/s. This is one sequential-read observation, not an application latency guarantee.
