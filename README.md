# Bienenelfe STACKIT Agent

A self-hosted assistant running Bienenelfe 1.1 on STACKIT, with Open WebUI, scoped research tools, validated Terraform examples and local image, video, speech and music models.

The assistant uses general knowledge by default and selects extensions when a request needs them. STACKIT sources include the PIM catalog, documentation, Cloud Framework, public service documents, CLI, SDK, Terraform provider and Landing Zone Accelerator repositories. The extensions are configured in YAML and Markdown; they do not modify Bienenelfe's model weights.

## Capabilities

- General conversation and an authenticated, OpenAI-compatible chat API.
- Source-backed research with bounded tool use, explicit citations and progress events.
- Terraform checks using a pinned provider schema and an isolated OpenTofu validator.
- Image analysis, image editing, text-to-image, text-to-video and image-to-video.
- Spoken recordings, music and automatically assembled video soundtracks from chat requests.

The reference deployment uses an `n2.28d.g2` VM with two L40S GPUs for Bienenelfe and an optional private `n2.14d.g1` worker with one L40S for higher-quality image/video generation. All inference runs on STACKIT. Model output can still be incomplete or incorrect; validation and retrieval do not establish factual correctness. See the [architecture](docs/architecture.md), [media profiles](docs/media.md) and [quality guide](docs/quality.md).

## Get started

For an existing installation, [restore operator access](docs/security.md#new-operator-machine) before running infrastructure commands. For a new environment, follow the [deployment guide](docs/deployment.md).

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements-dev.txt
make check
```

Checks run locally without cloud credentials, model downloads or GPU access. Deployments and live evaluations are explicit operator actions.

## Repository layout

| Path | Responsibility |
| --- | --- |
| `assistant/` | Profiles, plugin manifests, prompts and runtime policies |
| `services/` | Knowledge gateway, media worker, semantic search and validator |
| `infra/compute/` | Application/media VMs, network, access rules and storage performance |
| `infra/foundation/` | Secrets Manager and versioned S3 state storage |
| `deploy/` | Caddy, search and WebUI integration configuration |
| `scripts/` | Installation, deployment, configuration and recovery commands |
| `tests/` | Unit, integration and browser tests |
| `evaluation/` | Research/answer evaluation datasets and runners |
| `docs/` | User, developer and operator documentation |
| `examples/` | Standalone infrastructure examples |

`compose.yaml` is the application entry point. Deployment IDs, credentials, state, model weights, user uploads and test outputs are excluded from Git.

## Documentation

- [Documentation index](docs/README.md)
- [Profiles and plugins](docs/configuration.md)
- [Chat API](docs/api.md)
- [Images and videos](docs/media.md)
- [Speech, music and video soundtracks](docs/audio.md)
- [Longer films and automatic editing](docs/video-composition.md)
- [Operations](docs/operations.md)
- [Secrets, state and recovery](docs/security.md)
- [Contributing](CONTRIBUTING.md)

## License

Licensed under the [Apache License, Version 2.0](LICENSE).
