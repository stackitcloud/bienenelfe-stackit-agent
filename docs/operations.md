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
