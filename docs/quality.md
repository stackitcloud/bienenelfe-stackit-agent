# Testing and evaluation

Technical correctness and answer quality are separate concerns. Passing tests proves defined behavior under tested conditions; it does not prove that a model's claims are correct.

## Local checks

```bash
python3 -m pip install -r requirements-dev.txt
make check
```

This runs Python formatting/static checks, repository link/path checks, shell syntax checks and the isolated unit suites. No credentials, model weights, GPU or cloud resources are required. Unit files run in separate processes because service-local modules intentionally share names such as `app`.

| Location | Scope | Execution |
| --- | --- | --- |
| `tests/unit/` | Configuration, routing isolation, progress, retrieval, media boundaries, evaluation and state backup | `python tests/run.py` |
| `tests/integration/` | Explicit API/container checks requiring running dependencies | See `tests/README.md` |
| `tests/browser/` | Authenticated WebUI uploads, streaming, rendering and conversations | See `tests/README.md` |
| `evaluation/` | Source tasks, conversation scenarios, frozen evidence and model comparison | See `evaluation/README.md` |

Live tests consume GPU capacity and may create their own test chats/media. They are never run implicitly by `make check` or CI. Use synthetic data and export only the test's own artifacts; do not copy production databases into test environments.

## Answer quality workflow

1. Reproduce the task with its conversation context and record the active configuration/model revisions.
2. Classify the failure: routing, missing prerequisites, retrieval, evidence selection, generation, validation or transport.
3. Add a task or rubric that tests the underlying behavior, not a canned answer to one prompt.
4. Compare the same task set, source snapshots and generation parameters across candidate models/configurations.
5. Review factual correctness, completeness, source attribution and uncertainty separately from transport and latency metrics.

The evaluation catalog includes held-out tasks. Keep development and held-out splits separate. Generated answers and rubrics are not runtime knowledge or answer templates. A source-family hit, syntactically valid HCL or a citation URL is not sufficient evidence for correctness. Rubrics marked pending require human review before reporting a quality score.

## Retrieval and routing

Passage indexing preserves relevant sections of long documents. Candidate ranking combines lexical and semantic information; a bounded CPU reranker orders retrieved passages. Configuration is split between `assistant/assistant.yaml`, `services/semantic/index.yaml` and `services/semantic/reranker.yaml`.

Compare retrieval with and without reranking on identical candidate sets. Evaluate topic-scoped retrieval separately from the assistant's own source selection. Preserve exact repository revisions or web content hashes for reference evidence.

Conversation scenarios include a Landing Zone question followed by CLI VM provisioning in an empty project, plus the same CLI task in a fresh chat. Check topic changes, complete resource prerequisites, requested output format and whether previous answers are being repeated.

## Media verification

`evaluation/media_quality.py` creates repeatable typography, materials, spatial composition and motion samples. Run a baseline and candidate with the same prompts; record revision hashes, generation settings, runtime and peak GPU memory. Review outputs visually before promoting a profile. Its private artifacts are not committed. See [media operation](media.md#verification) for the GPU command.

The browser image-input scenario uploads a synthetic image, reads its text and colors, edits the circle color, creates a video from the edited result and then asks an unrelated text question. It checks status events, image content, video playback and topic isolation. Signed artifact URLs, input validation, private analysis answers and reference selection also have unit coverage.

Observed reference-system timings were approximately 15 seconds for image analysis, 65 seconds for an edit and ten minutes for the first image-to-video call. These are individual observations, not service-level objectives. The first video call was dominated by loading weights; exact requested motion was not reliably reproduced. Model quality and cold-start performance remain explicit evaluation dimensions.

## Document ingestion is separate from offer validation

Browser upload tests must verify that a native-mode chat receives the document,
that spreadsheet sheets/coordinates and saved formula values survive extraction,
and that a follow-up can reuse that evidence. Successful extraction is not proof
that a generated quote is commercially or technically correct.

Cross-provider comparisons still need explicit evaluation of suitable target
flavors (including larger alternatives when no exact size exists), per-volume
performance, licensing, price units, region, duration, optional scope and discounts.
A zero-result exact-CPU lookup must not be interpreted as proof that no comparable
service exists. Uploaded supplier prices or discounts are not evidence of target
provider prices or discounts. The quotation workflow now handles inventory estimates separately from exact-CPU
catalog enumeration. Regression checks must cover CPU/RAM rounding, capacity plus
per-volume performance, selected-vCPU Windows licensing, quantities, optional
scope, region and missing prices. Document-upload acceptance alone must still not
be reported as pricing-comparison acceptance. Commercial licensing eligibility
and ambiguous source data remain review requirements.

Recognized spreadsheet tables are parsed from typed cells, not transcribed by the
model. Synthetic tests include price columns containing CPU/RAM terms, optional
sections, reconciliation sheets with multiple sizing columns, per-volume required
versus achieved IOPS, monthly versus annual price columns, and IP quantities versus
monetary totals. For full-inventory browser acceptance, independently compare the
reported server/volume multisets to the source, verify selected-vCPU Windows
charges and every rate/quantity, and change only billing hours in a follow-up.
The inventory and rates must remain stable while all hourly charges scale by the
new hours. Missing commercial license prices still prevent calling the result a
complete commercial offer.

Quote presentation regressions include a detailed comparison followed in the same
chat by a German request for category totals. Verify a short German category table,
unchanged target totals and optional scope, no repeated server/SKU inventory, no
new price lookup, and reconciled monthly source categories. Include old English
quote messages and reports longer than the ordinary history excerpt limit. The
presentation language must follow the latest user request, including an explicit
switch of language, independently of document and prior-answer language.
