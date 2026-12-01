# Model and research evaluation

These datasets and runners are development tools. They are not runtime knowledge sources, prompts or canned answers.

## Datasets

| File | Purpose |
| --- | --- |
| `cases.yaml` | Development and held-out tasks, including multi-turn topic changes |
| `routing-cases.yaml` | Capability-selection tasks |
| `evidence-cases.yaml` | Retrieval checks against specific evidence |
| `reference-snapshot.yaml`, `evidence-snapshot.yaml` | Public reference documents, revisions and content hashes |
| `conversation-references.yaml` | Conversation-specific reference material |
| `backends.example.yaml` | Model endpoints and environment-variable credential references |

Use the same tasks, evidence snapshots and comparable parameters when comparing models. Configuring an endpoint does not provision its model. Frozen-evidence runs require a direct-inference backend. Rubrics marked `pending` need review before making a factual-quality claim.

## Operator commands

Run from the repository root with restored operator access:

```bash
python3 scripts/evaluate.py retrieval --limit 6
python3 scripts/evaluate.py end-to-end --ids pim-01,cli-04,framework-02 --limit 3
python3 scripts/evaluate.py frozen --ids cli-01,sdk-go-01,framework-02 --limit 3
python3 scripts/evaluate.py compare --scope global
python3 scripts/evaluate.py compare --scope topic
python3 scripts/evaluate.py end-to-end --ids conversation-lza-to-cli-vm,cli-vm-empty-project-fresh --limit 2
```

The wrapper uploads selected public evaluation files to a temporary directory, uses the VM's existing internal service key, and retrieves only its own result artifact. It does not export the production knowledge database, execute generated code or apply infrastructure. Runs consume inference capacity; keep the limits intentional.

Results live in ignored `evaluation/results/`. Preserve run metadata, configuration/model identifiers, code hashes and source hashes when comparing results. Inspect diagnostics and failure fields: the runner completing successfully does not imply the answers passed their rubrics. Source-family coverage, syntax validity and citation presence are technical signals, not factual proof.

Held-out tasks require an explicit `--split holdout`. Do not tune against them as if they were development cases. German questions and verbatim source snapshots are intentional multilingual regression fixtures.

See [the quality guide](../docs/quality.md) for the review workflow and [tests](../tests/README.md) for local and browser checks.

## Media comparisons

`media_quality.py` runs fixed image and motion prompts against the private media worker. It records model revisions, elapsed time and peak GPU allocation, then saves outputs for visual review. Add `--reference` to exercise analysis, editing and animation of the same image. Run it inside the media container with its existing environment; see [media verification](../docs/media.md#verification). Results belong in private operator storage, not this repository. Compare instruction following, reference preservation and motion as well as appearance; queue time and first-use model preparation affect elapsed time.
