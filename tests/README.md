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

Audio routing is checked by `integration/test_audio_routing_live.py` against the real language model, without GPU media jobs. Audio API and signed-reference boundaries are covered by the unit suites. Real audio generation and UI playback require the deployed audio models; keep recordings and signed links private.


### Audio acceptance

- `python tests/browser/test_media_webui.py --audio` checks speech and music playback, a single combined video request, and a soundtrack follow-up whose encoded video stream must remain identical. Add `--video-only` to repeat just the composite cases. It creates private test chats and downloads results to `MEDIA_TEST_OUTPUT` (default `/tmp/kolibri-media-ui`).
- `integration/test_audio_mix.py` runs inside the media image with `/app` on `PYTHONPATH`. It uses synthetic CPU audio/video to verify exact durations, unchanged video and rejection of overlong narration.
- `integration/test_audio_routing_live.py` runs inside the knowledge container with `/app` on `PYTHONPATH`. It uses the real planner and preparation, intercepts media submission, and verifies that the final component capabilities are available.
- `integration/test_audio_cancel_live.py` runs inside the media container. It submits its own synthetic music job, cancels it during model loading and checks that its supervisor and child processes disappear. It does not cancel other jobs.
- `evaluation/audio_quality.py --case speech --output /data/quality/audio-speech` runs inside the media container with `/app` on `PYTHONPATH`; use `--case music --seconds 120` or `--case song --seconds 20` for the other paths. It writes requests, signed job metadata, recordings and measured results to the private output directory. These probes consume the serialized GPU queue.

`integration/test_api_budgets.py` exercises the public direct-profile API without an explicit output override: it requests more than 2,048 output tokens and supplies more than 16,384 input tokens in a separate request. It uses `.local/webui-admin.json`, consumes the inference slot and writes only timing/usage reports to `.local`; no private chats are read.

For long-video composition, `integration/test_video_editing.py` runs CPU FFmpeg checks inside the media image; `integration/test_video_composition_routing.py` runs in the knowledge environment against the real language model without media submission. `MEDIA_TEST_IMAGE=/private/reference.png python tests/browser/test_media_webui.py --sequence` performs the real twelve-second GPU/UI acceptance and consumes media-worker capacity. See [composition verification](../docs/video-composition.md#verification).

Document upload regression: `tests/browser/test_document_upload_webui.py DOCUMENT
--prompt 'Read the attached document ...' --expect 'required evidence'` exercises
actual browser upload, extraction, native-mode chat and an optional `--followup`.
It requires explicit operator authorization and credentials; private files and
answers stay in `.local/document-check/`. Unit document tests use synthetic
workbooks to check sheet/cell preservation, cached and missing formula results,
authentication and resource limits.

For an inventory estimate acceptance test, use `test_document_upload_webui.py`
with an explicitly authorized workbook and request the complete priced comparison
in the first turn. Add `--followup` to change billing hours while retaining the
inventory. Review the saved answer against **all** source servers, optional scope,
individual volume requirements, selected SKU records, Windows core counts and
independently recomputed totals; checking for a nonempty answer is insufficient.
The report must distinguish priced infrastructure from excluded commercial
licenses. Private workbook values and test artifacts must remain in `.local/`.

`test_document_upload_webui.py --followup` can be repeated to exercise category
summaries and explicit language switches in the same chat. For quote summaries,
assert category totals match the preceding detailed quote and that no per-server
SKU list is repeated. Validate old English report input as well as German detail
output; a truncated prior quote must be rejected rather than undercounted.
