# Structured image plans

Image generation has a renderer-independent contract. The text model prepares it once; the media service validates and persists it before generation. A diagram's connections are compiled into explicit drawing instructions rather than freely rewritten by another language model. This improves the handoff, but a raster generator can still draw the wrong connection.

## Contract and SVG integration

The canonical implementation is [image_plan.py](../services/contracts/image_plan.py); the exported [v1 JSON Schema](../services/contracts/image-plan-v1.schema.json) is checked against it by the unit suite. Both Docker images copy this same module. There are no independent gateway/worker schema copies. The build contexts include only these services and the shared contract; credentials and deployment state are excluded.

The `ImagePlan` object has these fields:

| Field | Meaning |
| --- | --- |
| `schema_version` | `1.0`; unsupported versions are rejected |
| `operation`, `scope` | `create` + `complete`, or `edit` + `patch` |
| `representation` | `diagram` for a graph; `illustration` for a photograph or artwork without graph fields |
| `description` | Subject or requested local change; does not replace the structured graph |
| `nodes` | Stable lowercase IDs, visible labels, and `keep`, `add` or `remove` actions |
| `connections` | Required target connections between known IDs, optional label, direction `forward`, `both` or `none` |
| `remove_connections` | Forbidden endpoint pairs: remove connections in either direction between each pair; label and direction do not narrow removal in v1 |
| `preserve` | Additional requirements for content that must remain unchanged |
| `style` | Requested visual style; empty for edits without a style change |

See the [example patch](../examples/media/image-plan.patch.json). IDs are unique. Self-links, unknown endpoints, duplicate required pairs, required/removed conflicts and links to removed nodes are rejected. There are at most 16 nodes, 24 required connections and 12 removed pairs. Parallel edges, layout coordinates and exact graphical geometry are outside v1. The schema alone checks field types; consumers must also implement the cross-field invariants in `ImagePlan.coherent`.

A complete plan describes the intended target graph. A patch describes only an authorized change. Omitted nodes and edges in a patch are **not deletions**. Preserve all unmentioned content and layout. If a previously generated image has a plan, the next planning step receives it and reuses IDs for matching labels. A patch may introduce nodes needed to name existing endpoints whose IDs were not previously known. When the planner only knows a short user-supplied name, retained components are identified by that name without forcing a longer visible label to be renamed.

For SVG, consume the plan rather than extracting the generated raster. For a complete graph, create its nodes and edges. For a patch, resolve IDs against the base document, remove the specified pairs/nodes, add or retain required nodes/edges, and preserve the rest. The exported envelope carries parent job/plan references, so a consumer can follow the edit chain. A patch against an older image or an uploaded photograph does **not** contain a reconstructed full graph: an SVG consumer needs an existing structured base or a separate reviewed conversion first. Never treat that patch as a complete diagram.

## Stored artifacts and APIs

Each planned job stores:

- `request.json`: the validated request and plan; signed image URLs are not stored.
- `plan.json`: `{schema_version, sha256, plan, references}`. `sha256` covers canonical JSON of the plan: UTF-8, sorted keys, no insignificant whitespace, all default fields included. Each reference records the normalized input PNG's SHA-256 and, for local generated images, its job ID and parent plan hash when available. It contains no image bytes or access tokens.
- `result.json`: model/seed metadata, plan hash, drawing prompt, visual review and bounded attempts for diagrams.
- `attempt-0/`, optionally `attempt-1/`: generated images, requests and visual-review evidence for diagram jobs.

The image service accepts optional `image_plan` on its authenticated `POST /jobs` endpoint. A planned edit requires an image; a planned creation cannot take one. Diagram edits currently take one reference. Existing unplanned API calls remain supported.

`GET /jobs/{id}/plan` returns the envelope with the internal service authorization. `POST /plans/reference` with `{url: <signed local image URL>}` resolves the previous plan, or `null` for an older image; arbitrary URLs are rejected and never fetched. Both endpoints require the service bearer token.

The existing job status includes `plan_url`. The chat shows **Download image plan (JSON)** alongside the image. `GET /media/jobs/{id}/plan.json?expires=...&key=...` uses the same scoped signature and expiry as the image. Anyone with this link can read the plan until expiry; share it with the same care as the image. Retention and deletion follow the job's existing media retention policy. Copy plans you need permanently into your own authorized document storage.

## Planning, rendering and review

`assistant/prompts/image-plan.md`, configured by `prompts.image_plan`, contains the editable planning policy. The gateway plans from the current request, bounded history, selected create/edit operation and previous plan when available. It validates the result and permits one schema-repair call with the actual validation errors. It never silently falls back to unstructured generation after a failed plan. This adds up to two bounded text-model calls per image. New images and reference edits use the same contract; general text questions and other media types are unaffected.

For FLUX diagram jobs, the free-form prompt upsampler is bypassed. `compile_prompt` turns the graph and preservation requirements into the final drawing instruction deterministically. References are passed directly to the image model. Other illustrations retain the visual prompt upsampler, with the original plan's requirements appended as binding constraints. This is not a proof that a generative model follows those constraints.

Diagram jobs run a visual inventory using the configured vision model. The model sees the output and, for edits, the original reference plus the component IDs/names. It does **not** receive the requested connections or the target graph: asking a model to confirm an expected diagram can bias its observations. It inventories visible nodes and edges, including arrow direction and labels, and flags incomplete or ambiguous observations. Code then compares that inventory to required and forbidden links. It also checks unexpected connections between named components. The review stores the observed graph for inspection.

For edits, a separate preservation observation covers other components, text and layout; code compares the before/after edge inventories outside the requested change. Observations are short and decoding suppresses repeated phrases. Malformed or incomplete inventories are `uncertain`, never a pass. A complete inventory can still be wrong: this is a model-based diagnostic, not geometric verification.

A definite failure allows at most **one** new render, using the same immutable plan and original image, a different seed and additional emphasis on failed check IDs. It does not recursively edit its own flawed output or allow reviewer prose to invent new requirements. The result with fewer failed checks, then fewer uncertain checks, is selected; ties retain the first attempt. Failures and uncertainty remain visible in the chat. A pass is explicitly labeled an automated model assessment, not a guarantee of correct topology. This check is not independent technical/source verification of the architecture itself.

## Validation

`make check` covers schema consistency, graph constraints, hash stability, signed-plan access, scope validation, incomplete review handling, immutable references and the retry limit. `tests/integration/test_image_plans_live.py` checks ordinary artwork, a complete graph and a graph patch against the live text model without generating media.

For an authorized private regression, run `tests/browser/test_media_followup_history.py` with `MEDIA_TEST_HISTORY`, `MEDIA_TEST_OUTPUT` and `MEDIA_TEST_REQUIRE_PLAN=1`. It copies the supplied history into a separate test chat, submits its final user request and checks the new image, plan download, matching hashes, patch scope and bounded review attempts. Original chats are not modified. Keep histories and outputs outside Git and inspect the resulting image yourself; successful contract transport does not establish visual accuracy.

### Observed limits in a private architecture-edit check

The existing conversation, including earlier refusals, produced a validated patch, an edited image, a matching plan hash and a downloadable JSON plan in the UI. The requested edge removal and replacement were represented correctly. Visual inspection still found the old connection in the raster output. An initial target-aware vision check incorrectly accepted it; the deployed check therefore uses a blind graph inventory and deterministic comparison instead. On the same output, that inventory marked the edges incomplete and returned uncertainty rather than success.

This test establishes contract transport and honest handling of an inconclusive check, **not** reliable correction of architecture diagrams. Generated diagrams still require visual review. The future SVG renderer can implement graph changes deterministically when it has a structured base document. Private conversations, diagrams and result artifacts are not stored in the repository.
