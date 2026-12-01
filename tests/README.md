# Tests

Run `python tests/run.py` from the repository root for isolated unit suites. Dependencies are in `requirements-dev.txt`; no credentials, model downloads, GPU or cloud resources are needed.

## Live checks

Integration and browser suites are explicit operator tools. They consume service capacity and some create test accounts, chats or media. Read the selected test before running it. Use synthetic data, an authorized deployment and private credentials; never copy a production database for tests.

- `integration/test_auth.py` and `integration/test_webui_stream.py` use the operator's ignored bootstrap credentials and public deployment URL.
- `integration/test_knowledge.py`, `test_retrieval.py`, `test_validator.py` and other service-local checks run inside the relevant container with its existing environment. They are not standalone local unit tests. Transfer only the chosen public test script to a temporary path and invoke it with `/app` on `PYTHONPATH`.
- `integration/test_assistant_runtime.py` requires a disposable knowledge container with a writable copy of the source configuration, a synthetic empty database and a test service token. It must not run against production data or the active configuration release.
- `browser/` tests use Playwright and the operator's `.local/webui-admin.json`. Install Chromium with `python -m playwright install chromium`.
- `integration/test_video_memory.py` runs in the media image and compares chunked and unchunked feed-forward calculations using synthetic CPU tensors. It needs the media dependencies, but no GPU, model weights, credentials or production database.

Examples from the operator checkout:

```bash
python tests/integration/test_auth.py
python tests/browser/test_webui_progress.py
python tests/browser/test_image_input_webui.py
```

The image-input test generates its own fixture, creates its own chat, checks analysis, editing and video playback, and stores artifacts under `/tmp` by default. Other browser checks store their own results under `.local` or a configured output directory. These files are not publication artifacts.

See [quality evaluation](../docs/quality.md) for task datasets, held-out splits and the limits of automated diagnostics.
