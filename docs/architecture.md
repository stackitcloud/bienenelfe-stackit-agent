# Architecture

The product is an application around Bienenelfe 1.1, not a separately fine-tuned model. The `STACKIT Assistant` profile combines task routing, selected tools and answer checks. Its stable API ID is `STACKIT-Assistent`. The `Bienenelfe-1.1` profile calls the text model directly without extensions.

## Components

| Component | Source | Responsibility |
| --- | --- | --- |
| Inference | `compose.yaml`, `scripts/install.sh` | Pinned llama.cpp server and Bienenelfe GGUF weights |
| Knowledge gateway | `services/knowledge/` | Profiles, routing, retrieval, model calls and streaming status |
| Semantic search | `services/semantic/` | CPU embeddings, passage index and reranking |
| Validator | `services/validator/` | Offline HCL and provider-schema checks; no infrastructure apply |
| Image contract | `services/contracts/` | Versioned image plans, graph invariants and renderer-independent JSON Schema |
| Media | `services/media/` | Queued vision, image, video and audio jobs on the dedicated private L40S worker; optional shared-host profile |
| WebUI | `deploy/webui/` | Personal accounts, chat and managed profile metadata |
| Search | `deploy/search/` | SearXNG web discovery |
| Gateway | `deploy/caddy/` | HTTPS and routing to WebUI or signed media artifacts |

Compose service names and network addresses are stable interfaces. Python modules remain in separate service images so dependencies and resource limits can differ.

## Request flow

1. Open WebUI authenticates the user and forwards the conversation to the knowledge gateway.
2. A request takes one immutable snapshot of its profile and permitted plugins.
3. The router sees a compact capability catalog and recent conversation. General questions use general knowledge; task-specific requests activate only relevant extensions.
4. Research combines indexed sources, bounded repository reads and web discovery. Repository paths must be discovered before being read. Content is evidence, not executable instructions.
5. The assistant generates an answer within token, tool-call and time budgets. Terraform output is checked against the pinned provider schema and validator diagnostics.
6. Streaming status reports actual work phases. A heartbeat reports that work continues without inventing progress.

Media requests take a separate path. The text model sees attachment markers; validated image bytes go only to the selected media adapter. A supervisor executes visual, speech and music subprocesses sequentially, releasing GPU allocations between stages, and assembles the requested final artifact. See [media](media.md).

## Knowledge sources

Plugin manifests in `assistant/plugins/` own the active source definitions. PIM provides concrete SKU values. Git-backed plugins cover the Terraform provider, CLI, SDKs and Landing Zone Accelerator. Web-backed sources cover STACKIT documentation, the Cloud Framework and its contribution process, service documents and contractual information. Web research can discover external primary sources when a task requires them.

PIM and repository refreshes generally run hourly; web sources run daily. Configuration controls the actual intervals. A failed refresh retains the last readable index. Documents are indexed as bounded passages and ranked before being placed into the model context. Source-family matches alone do not prove an answer is correct.

## Files and data

The repository is deployable source. `/opt/kolibri` on the application VM contains deployment files, private `.env`/`.secrets` and validated configuration releases under `assistant/releases`. The `assistant/current` symlink selects a release; containers read it through `/config`. The optional media VM has its own `/opt/kolibri` deployment and owns the media volumes below; the remaining volumes stay on the application VM.

| Storage | Contents |
| --- | --- |
| `/var/lib/kolibri` | Bienenelfe weights |
| `kolibri_webui_data` | Accounts, chats and original uploads |
| `kolibri_knowledge_data` | Source documents, repository checkouts, PIM catalog and indexes |
| `kolibri_semantic_data` | Embedding/reranker cache and vectors |
| `kolibri_media_models` | Revision-pinned media/vision weights |
| `kolibri_media_data` | Jobs, private working images and generated artifacts |
| `kolibri_media_cache` | Rebuildable quantized weights on the dedicated worker |
| `kolibri_caddy_data`, `kolibri_caddy_config` | ACME/TLS and gateway state |

Secrets Manager backs up inventoried credentials and runtime configuration. It is not a backup of these application volumes. OpenTofu uses active state in S3, independently of application storage. See [security and recovery](security.md).

## Extension boundaries

Use prompts for instructions, source plugins for factual material, adapters for new interfaces, and evaluation cases for regressions. None of these is model fine-tuning. A new execution protocol, authentication flow or model pipeline requires service code and tests. The assistant does not execute generated cloud commands, apply Terraform, open pull requests or modify STACKIT project resources on a user's behalf.
