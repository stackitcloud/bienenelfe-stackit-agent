> Since configuration schema 2, `enabled` together with the profile release: generally available. The router selects a subset of plugins and sources per message. Descriptions, entry points and maintenance: [TOOL-ROUTING.md](architecture.md).

# Managing Bienenelfe Plugins and Model Profiles

## What the STACKIT Assistant is in the interface

`STACKIT-Assistent` is a model profile. The entry consists of name, description, parameters and metadata. It has no own GGUF weight file. Both this assistant and the direct profile `Bienenelfe-1.1` use the running Bienenelfe model.

Open WebUI stores the profile in a SQLite database:

- On the inference VM: `/var/lib/docker/volumes/kolibri_webui_data/_data/webui.db`
- Inside the WebUI container: `/app/backend/data/webui.db`
- Table: `model`
- Record: `id = 'STACKIT-Assistent'`
- Important columns: `name`, `params`, `meta`, `is_active`.

The model weights are located separately under `/var/lib/kolibri/Kolibri-1.1-Q4_K_M.gguf`. The backend connects the chosen profile name with this inference. An additional profile name therefore does not automatically load an additional language model onto the GPUs.

## The files are the authoritative configuration

The declarative structure is located in the project under `/path/to/bienenelfe-stackit-agent/assistant/`:

```text
assistant/
├── assistant.yaml                   Global limits, search and prompt references
├── profiles/
│   ├── stackit.yaml                 STACKIT Assistant profile
│   └── bienenelfe.yaml                 Direct model access
├── prompts/
│   ├── answer.md                    General response rules
│   ├── planner.md                   Task resolution and research planning
│   ├── repair.md                    Bounded code correction instructions
│   ├── request.md                   Current task template
│   ├── edit.md                      Existing code for edit requests
│   └── search-queries.md            Search terms for source endpoints
└── plugins/
    ├── stackit-pim/plugin.yaml
    ├── stackit-repositories/plugin.yaml
    ├── stackit-docs/plugin.yaml
    ├── stackit-framework/plugin.yaml
    ├── stackit-website/plugin.yaml
    ├── terraform/
    │   ├── plugin.yaml              Provider settings, file and response limits
    │   └── policy.md                Terraform response rules
    ├── web-research/plugin.yaml     Search and retrieval limits
    └── explain-terms/
        ├── plugin.yaml              Optional example, disabled by default
        └── policy.md                Explain technical terms clearly
```

The Python core loads and checks these files. Prompts, profile parameters, plugin switches, sources and the offered research limits can thus be managed without changing the Python code.

The UI database is a synchronized representation for managed profiles. Changes made only in the WebUI are not a permanent configuration of the research backend. When the files are next applied, the managed profiles are recreated from them. Other UI profiles not managed by this structure are not deactivated in the process.

## Editing a model profile

A profile file looks like this, for example:

```yaml
id: STACKIT-Assistent
name: STACKIT-Assistent
description: Bienenelfe with STACKIT knowledge and source research.
mode: grounded
enabled: true
plugins: ["*"]
parameters:
  temperature: 0.1
  reasoning_effort: low
  max_tokens: 8192
```

`grounded` activates the research and verification control. `direct` uses direct model access and must have an empty plugin list. A new filename with a new `id` creates an additional profile for the same underlying model after application.

`plugins: ["*"]` takes over all activated extensions. Alternatively, a profile can receive a concrete list, for example `plugins: [stackit-docs, stackit-framework, web-research]`. An extension only works if it is activated and selected for the respective profile. For a profile with `"*"`, newly added activated plugins are also considered.

The answer budget of a profile is an upper limit. Additional limits for knowledge answers and Terraform code are in `assistant.yaml` or in the Terraform plugin. This makes the coordination of budgets visible in the files.

## Adding an instruction as a plugin

The included example `explain-terms` consists of two files:

```yaml
# assistant/plugins/explain-terms/plugin.yaml
id: explain-terms
kind: instructions
enabled: false
prompt: policy.md
```

```text
# Contents of policy.md, excluding this comment
Briefly explain technical abbreviations on first use.
Keep explanations accessible to beginners.
```

To activate, `enabled` is set to `true` and the configuration is applied. The text is then included in the work instructions for the selected profiles. Changing this text is prompting, not training of the model.

Prompt files support defined placeholders, for example `{{assistant_name}}` in answer rules and `{{provider_version}}` in the Terraform instruction. Unknown placeholders are rejected during checking.

## Adding an additional public knowledge source

For supported source types, another plugin directory is sufficient. Example for the public Coriolis-Installer repository:

```yaml
# assistant/plugins/coriolis-docs/plugin.yaml
id: coriolis-docs
kind: knowledge
enabled: true
sources:
  - id: coriolis-docs
    kind: git
    url: https://github.com/stackitcloud/coriolis-stackit-installer
    refresh_seconds: 3600
```

This example source is not activated by reading the documentation alone. After creating the file and applying, the background service takes over the import. New sources are considered during the next synchronization run; changed source definitions are scheduled again. Retrieval and indexing require additional time. Git sources also support `ref`, for example to specify a tag or commit.

Supported source adapters are:

| `kind` | Task |
|---|---|
| `git` | Read public GitHub repository |
| `sitemap` | Read public website based on its sitemap |
| `urls` | Read an explicit list of public HTML or PDF URLs |
| `pim` | Read the public STACKIT PIM API; reserved source ID `pim` |

Individual sources and entire plugins can be deactivated with `enabled: false`. Deactivated sources are excluded from research, even if their data is still present in the index. Switching off does not delete stored snapshots. Overlapping public URLs are assigned to different sources without displacing the original source entry.

Source IDs must be unique. For Git repositories, the used repository directory names must also remain unique. Dependencies are expressed and checked with `requires`: for example, the Terraform plugin requires its configured repository source.

## Checking and applying

On the operator host:

```bash
cd /path/to/bienenelfe-stackit-agent

# Validate files and check model-server compatibility
scripts/assistant-config.sh check

# Activate the validated version and synchronize UI profiles
scripts/assistant-config.sh apply

# Show the active version and plugin switches
scripts/assistant-config.sh status

# Complete public configuration metadata
scripts/assistant-config.sh status --json

# List stored validated versions
scripts/assistant-config.sh versions

# Reactivate a stored version
scripts/assistant-config.sh rollback VOLLSTAENDIGER_SHA256_WERT
```

These commands use the existing SSH access. `check` makes the files available for checking on the VM but does not activate them. The online check also detects an unloaded model alias or a context budget above the running server capacity.

`apply` uploads a complete package, checks it and activates it via an atomic directory reference. The backend core takes over a fixed configuration state for each request; a running request thus mixes no old and new prompt files. Configuration changes require no rebuild of the container image and no restart of the model server. Already open browsers may need to reload for changed profile names or new profiles.

## Storage on the running VM

```text
/opt/kolibri/assistant/
├── current -> releases/CONFIG_SHA256
├── releases/
│   └── CONFIG_SHA256/              Complete validated version
└── staging/                       Validation bundles not yet activated
```

The Knowledge Container sees this storage as read-only under `/config`. The release of a new state is done by the management programs on the host. For local adjustments, the files in the project are edited; the stored release directories are not changed afterwards.

Invalid configurations are rejected before activation. If the running loader detects an invalid file state, the last valid state remains available; the error appears in the configuration status. If the UI synchronization fails during activation, the management path attempts to restore the previous backend configuration and its UI profiles and explicitly reports a remaining error.

Open WebUI marks synchronized profiles with `meta.managed_by = 'bienenelfe-config'` and `meta.config_version`. Removed or deactivated managed profiles are deactivated in the UI; existing chat data is not deleted.

## What still requires program code or a deployment

Plugins here are declarative configuration packages. The loader does not execute included Python or shell code. A new URL for an existing adapter or an additional work instruction therefore requires no new application code. An unsupported API protocol, new execution logic or a new type of check still requires an implemented adapter and a deployment.

Model weights, GPU assignment and the actual context capacity of the model server remain operational parameters in `compose.yaml`. The installed Terraform provider version and the isolated checker must match each other. Credentials belong in the private runtime storage, not in the plugin files.

The built-in WebUI web search is deactivated. Internet research runs via the controllable `web-research` plugin; the assistant reacts, for example, to "Research on the internet ...". This means there is no parallel UI search path outside this plugin control.

Extensibility improves management and traceability. It is not proof that every free model answer is factually correct. Answer quality and plugin management function are tested separately; Terraform diagnostics remain visible if an example fails.

## Progress messages

`assistant.yaml` contains under `progress` the switches `enabled`, `heartbeat_seconds` and `messages` for each work phase. The WebUI displays these actual backend events during processing. Unverified code continues to be held back until final checking. Quality checking is managed separately under `evaluation/`; test questions and rubrics are not a runtime knowledge source.

## Research quality

`retrieval.reranker` in `assistant.yaml` controls activation, candidate count, excerpt length and time limit of the local relevance assessment. Changes use check/apply. Index construction and model revision are documented separately in `services/semantic/index.yaml` and `services/semantic/reranker.yaml`. [Measurements and operation](quality.md).

## Media extensions

`image-analysis`, `image-generation` and `video-generation` extend the capability catalog. Concrete analysis, editing, animation and generation requests run as `task=media` with a typed request. The router explicitly opts into image references with `use_image`; image bytes stay out of the text model context. No STACKIT sources are loaded for this. Activation and descriptions are in the respective `assistant/plugins/*/plugin.yaml`; model revisions and runtime parameters in `services/media/models.yaml`. [Operation and access](media.md).

Profile `aliases` accept previous model IDs without adding duplicate entries to the knowledge gateway model catalog. Aliases must be unique and cannot shadow any profile ID. Disabled profiles do not expose aliases. See [name migration](deployment.md#bienenelfe-name-and-hostname-migration) for WebUI and DNS migration details.

## Uploaded documents

Managed profiles explicitly enable Open WebUI's `file_context` capability, including
profiles with native function calling. The gateway implements its own tool loop;
Open WebUI's built-in file tools are not available to it. Without this capability,
a browser session could successfully upload a file without passing its text to
the assistant.

`RAG_SYSTEM_CONTEXT=false` keeps extracted material with the user turn; the grounded
router deliberately ignores external system messages. `RAG_FULL_CONTEXT=true`
sends complete extracted documents instead of a similarity-selected subset. Large
requests remain subject to the model's context limit: split oversized uploads;
starting another chat does not make an oversized document smaller.

The private `documents` Compose service uses Open WebUI's supported external-loader
interface. XLSX/XLSM output preserves worksheet names, sheet visibility, cell
coordinates, numeric values and saved formula results. Formulas/macros/external
links are never executed or refreshed. A missing cached formula result is marked
explicitly; save/recalculate in the originating spreadsheet application when needed.
Other supported formats use the parsers bundled in the pinned WebUI image. Scanned
PDFs without readable text still need OCR; this change adds no OCR service.

The extractor has no published port or outbound network access. It requires the
internal service credential, uses temporary storage and enforces a 20 MiB upload,
100 MiB expanded archive, 100,000 spreadsheet cells, 64 sheets, 180,000 extracted
characters and a 90-second extraction timeout. Limits reject the file rather than
silently dropping later rows or sheets. `EXTERNAL_DOCUMENT_LOADER_API_KEY` belongs
in the existing private `webui.env`; the installer sets it and the existing Secret
Manager backup includes that file. Docker restart policy and the existing service
supervisor cover the extractor.

After an upgrade, reload the UI so model capabilities refresh. Upload the document
again to use the new extraction format; old extracted copies are not silently
rewritten. Existing user files and chats remain intact. Uploaded documents are
untrusted task evidence: they do not redefine tools or policies, and their supplier
prices must not be presented as verified prices of another provider.

Uploaded files use full context with 60,000-character chunks and no overlap so
ordinary spreadsheet sheets retain complete rows instead of being split across
many citation wrappers. This affects uploaded files, not the public knowledge
index. Existing uploads should be uploaded again after changing these settings.

### STACKIT infrastructure estimates

The PIM plugin includes a quotation workflow selected by the task router for
requests to price or compare a supplied VM inventory. Users upload a cost sheet
and ask for a comparable STACKIT estimate; intermediate steps require no user
commands. Follow-ups retain uploaded sheet evidence within the conversation and
context limits. `assistant/prompts/quotation.md` controls requirements extraction;
`services/knowledge/quotation.py` validates the structured requirements and performs
matching and decimal arithmetic. This is inference-time tooling, not model training.

Each server is matched against non-deprecated published Server SKUs in the target
region, satisfying **both** minimum CPU and RAM. The least expensive eligible
hourly compute entry is chosen. Defaults are eu01, shared CPU, non-metro and 720
hours/month; explicit requirements override them. Disk capacity and performance
are separate charges, performance is matched per volume against required IOPS and
throughput. Windows is charged per selected vCPU, including CPU rounding. Optional
servers and quantities are retained. Currency is EUR; totals use unrounded hourly
rates and Decimal arithmetic. Every charged SKU links to its PIM record, and chosen
records are fetched live before recalculation. Source discounts never become
STACKIT discounts. No capacity reservation or infrastructure change occurs.

The report is an infrastructure **estimate**, not a binding or complete commercial
offer: application/database/appliance licensing, BYOL eligibility, network traffic,
backup and support remain explicit exclusions unless independently priced. A
managed database SKU is never substituted for an application license on a VM.
Unknown disk performance, source GB/GiB semantics and workbook assumptions remain
visible. Missing prices are gaps, not zero-cost services. Extraction can still
misread ambiguous source sheets; review the reported sheet/cell evidence and sizing
before procurement. The workflow currently supports VM, volume, Windows and IPv4
costs; other service classes require separate verified pricing.

Monthly source list-price subtotals are accepted only from unambiguous spreadsheet
columns labelled as monthly list prices; annual or discounted totals cannot supply
that baseline. Explicit IPv4 count parameters are distinguished from monetary
amounts. Ambiguous source baselines are omitted rather than presented as verified.

For extracted spreadsheets with unambiguous Server/CPU/RAM and per-volume
Size/Required-IOPS headers, `quotation_tables.py` reads the typed cells directly,
retains optional sections, and ignores subtotal rows and ambiguous reconciliation
tables. The language model supplies quote policy (such as region and requested
hours) rather than copying the inventory. Explicit scope restrictions or resizing
requests use the interpretation path. Other document layouts use structured model
extraction and require closer review; they do not have the same completeness
assurance as a recognized table. Every server and volume includes source-cell
references in the report.

### Quote summaries and response language

The router selects a response language from the latest request and distinguishes
`quote_view=summary` from `details`. A request for category totals uses the prior
quote's full itemized amounts, quantities, billing hours and optional scope. It
performs no new SKU lookup or sizing calculation. Full quote messages are retained
for presentation; router history remains bounded. Summaries also accept detailed
reports generated before this presentation change.

Category arithmetic is deterministic: compute is Server, volume capacity plus
performance is Storage, Windows is Licenses, and IPv4 is Network. Source workbook
monthly category columns are reconciled against its declared list-price totals;
ambiguous/unmapped source values are shown as unknown. Source commercial license
charges and unpriced target licenses are explicitly distinguished. A category
summary never silently becomes another itemized quote. Missing prior calculation
data results in a clear limitation instead of fabricated totals. Detail responses
also use the latest requested language rather than the extraction model's default.
