# Contributing

Maintainer: [Lukas Weberruß](https://github.com/lweberru).

## Development setup

Use Python 3.12 or newer and a separate virtual environment:

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements-dev.txt
make check
```

Run `make format` to apply the repository's Python style. `make check` is read-only apart from normal tool caches and temporary test files. Live integration/browser tests require explicit operator setup; they are not part of the default check.

## Change boundaries

- Put instructions, source definitions and profile settings in `assistant/`.
- Put protocol adapters and service logic in the owning directory under `services/`.
- Keep cloud resource definitions in the appropriate `infra/` module.
- Keep deployment and recovery commands in `scripts/`, not in test files.
- Add behavioral regressions to `tests/` or `evaluation/`; never put expected answers into runtime prompts.
- Update the existing guide in `docs/` instead of adding a dated status report at the repository root.

Changes to infrastructure or cloud-init need a reviewed OpenTofu plan. Application changes need relevant tests and, where appropriate, an explicit live check. Record the checks performed and meaningful limits in the pull-request description. A passing model request is not proof of answer correctness.

## Language and documentation

Repository documentation, code comments, prompts and default product interface text use English. Generated answers should follow the user's language. German evaluation prompts, expected tokens and original source quotations are intentional fixtures and must retain their meaning.

Use stable examples and placeholders. Do not commit project IDs, deployment hostnames/IPs, credentials, state, plans, model weights, user content or local test outputs. Consult [security and recovery](docs/security.md) before changing credential handling.

## Commit identity

Use your own Git author identity. A GitHub-verified address or your account's GitHub Noreply address links commits to your contributor profile. Do not add a bot identity as author or co-author on someone else's behalf.
