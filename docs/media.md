# Images and Videos from the Chat

In the **STACKIT Assistant** profile, Bienenelfe selects a media extension for matching image analysis, editing and generation requests. Bienenelfe formulates the visual request; a separate service generates the medium locally on the STACKIT VM. The direct **Bienenelfe-1.1** profile has no extensions.

Examples:

- "Generate a photorealistic image of a hummingbird in front of a blue flower."
- "Create a three-second video: A red paper airplane glides through a bright room."
- Upload a screenshot: "Explain this screenshot and read the error message."
- Upload a photo: "Replace the background with a forest; preserve the subject."
- Follow up: "Make a three-second video from this image, with a slow camera pan."

Speech, music and video soundtracks are described in [audio generation](audio.md). The image appears in the chat; the video appears as a playable video. Both have a download link. The chat reports queue, prompt preparation and model loading; generation step counts appear when the pipeline provides them. Explanations about image models, scripts, or searching for existing images do not trigger generation.

Structured image and diagram handoffs, JSON downloads, visual review and the integration contract for future SVG rendering are described in [image plans](image-plans.md).

## Models and Limits

The dedicated worker uses `services/media/models.quality.yaml`. It has its own L40S GPU; Bienenelfe keeps the two GPUs on the application host. The original shared-host profile remains available in `services/media/models.yaml` for rollback and smaller installations.

| Function | Dedicated quality profile | Shared-host profile |
|---|---|---|
| Text → Image | FLUX 3 Image Klein, 5.6B transformer in BF16, 16 steps | FLUX.2 klein 4B, four steps |
| Image → Edited image | FLUX 3 Image Klein, 16 steps with reference-aware prompt preparation | FLUX.2 klein 4B, four steps |
| Image → Analysis / OCR | Qwen3-VL-4B-Instruct | Same model |
| Text → Video | Wan 2.2 TI2V 5B, 40 steps | Wan 2.1 T2V 1.3B, 50 steps |
| Image → Video | Wan 2.2 I2V A14B, two NF4 experts with LightX2V adapters, four steps | Wan 2.2 TI2V 5B at reduced resolution |

Generated images use 1328 × 1328, 1472 × 1104, or 1104 × 1472. FLUX edits and shared-host images use 1024 × 1024 or 1024 × 768 / 768 × 1024. The quality video profile uses 1280 × 704 or 704 × 1280 (960 × 960 for square video). Text-to-video runs at 24 fps; reference-image animation runs at 16 fps. Videos are silent by default; requested speech and music are generated and mixed automatically. See [audio and soundtracks](audio.md). Individual clips in the dedicated profile accept one to ten seconds; the shared-host profile remains limited to five seconds. Generation uses the model's 4k+1 frame grid, then removes only surplus final frames so the exported duration is exact. Unsupported durations are rejected rather than silently shortened. No loops or slow-motion stretching are used to reach the requested duration. These are native generation settings, not post-generation upscaling or frame interpolation.

The queue runs one task at a time, with at most three active/waiting tasks. Only the current task's model occupies the GPU; its subprocess exits afterwards. This bounds GPU memory but adds loading time. The dedicated worker has a 40,000 MiB PyTorch allocation budget and 44 GiB container RAM limit. For images and diagrams, FLUX 3 first runs its separate 9B prompt upsampler, releases it, and then loads the image pipeline with its 4B text encoder. Diagram plans are stored separately and do not replace or extend the visual prompt. Experimental graph review is disabled by default. These stages run sequentially on the same GPU in BF16 (VAE in FP32); neither the prompt model nor the image transformer is quantized. Wan I2V keeps its two NF4 experts resident, encodes the prompt once and moves the text encoder back to CPU. Its token-wise feed-forward layers run in chunks to bound activation memory without splitting temporal attention. Expandable CUDA allocation segments reduce fragmentation. The shared-host FLUX 2 and smaller video pipelines use model CPU offloading. The first request after a model/library change saves revision-keyed quantized weights in `kolibri_media_cache`; subsequent requests load that cache instead of quantizing the original transformers again. This cache contains derived public model weights, not user prompts or images, and can be rebuilt. GPU overhead outside the PyTorch allocator is not included in that budget.

The quality profile prioritizes output over speed. More parameters, more steps or higher resolution do not guarantee better results for every prompt. Check object counts, instructions, preservation of reference images, anatomy and temporal consistency; a successful API response is not a quality measure. Exact text, faces, camera movements and physical interactions remain fallible. Uploaded-video editing and lip synchronization are not implemented. For group photos, small or partially hidden faces are particularly challenging. Subtle movement, a fixed camera and an explicit request to preserve appearance reduce avoidable changes, but this pipeline does not enforce or verify facial identity. It does not replace faces after generation. Reference-video negative prompts omit "static image" and discourage morphing, flicker and additional people when classifier-free guidance is enabled. The four-step LightX2V profile disables that guidance and relies on reference conditioning and the positive prompt. When the user explicitly requests unchanged subjects, visual preparation sets `preserve_appearance`; the worker adds the configurable `preservation_prompt` from the model YAML. This is a requested constraint, not an identity check or guarantee.

FLUX 3 uses the [FLUX Kommunity License](https://huggingface.co/black-forest-labs/flux-3-image-klein/blob/main/LICENSE.md); it is not Apache-2.0. Operators must meet its applicable usage terms. The other image/video model cards listed here state Apache-2.0. Local execution incurs compute and storage costs but no external inference API fee. The accelerated I2V profile uses separate, pinned high-noise and low-noise [LightX2V adapters](https://huggingface.co/lightx2v/Wan2.2-Distill-Loras) with guidance 1.0 and scheduler flow shift 5.0. Four-step distillation is a trained adapter, not simply reducing the base model's step count. Sources: [Wan I2V A14B](https://huggingface.co/Wan-AI/Wan2.2-I2V-A14B-Diffusers), [Qwen-Image-2512](https://huggingface.co/Qwen/Qwen-Image-2512), [FLUX Base](https://huggingface.co/black-forest-labs/FLUX.2-klein-base-4B), [Wan TI2V](https://huggingface.co/Wan-AI/Wan2.2-TI2V-5B-Diffusers), [Qwen3-VL](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct), [Diffusers quantization](https://huggingface.co/docs/diffusers/quantization/bitsandbytes).

## Uploads and Follow-ups

Select **STACKIT Assistant**, reload the page after deployment, then attach a PNG, JPEG or WebP using the chat attachment button, drag-and-drop or clipboard paste. Ask what to analyze, change or animate. The direct **Bienenelfe-1.1** profile remains text-only.

The managed profile enables Open WebUI's **vision** capability. This controls image uploads; the separate native Open WebUI image-generation/editing switches are not used by these plugin adapters. Open WebUI checks access to uploaded files and converts them to data URIs before forwarding the chat request. Bienenelfe sees attachment markers, not image bytes. The router selects a task-specific local model. Images do not enter the document retrieval index through this workflow.

The most recent uploaded image batch or generated image in the supplied chat history is the available reference. A new upload replaces older references. A follow-up uses that image only when the router sets `use_image: true`; unrelated text questions retain the ordinary route. Two operations in one turn share the incoming reference, so request chained editing and animation in separate turns. Old images outside the bounded conversation window must be attached again.

You can discuss an image and then request a correction in the same chat without uploading it again. The router distinguishes a request for a changed image (`kind: image`) from a question about its contents (`kind: analysis`) and a general explanation. Earlier assistant refusals do not override the active capability catalog. This remains a model decision, so routing can still be wrong; diagnostic traces record `reference_image_count` without image bytes or signed URLs. Image editing uses a generative raster model, not an editable diagram graph: inspect labels, connections and unchanged areas in the result. It cannot guarantee exact diagram topology.

The routing call receives a structured record with a separate current request, bounded history and adapter-reported reference count. Previous assistant replies retain their role labels inside that record but are not replayed as the router's own assistant turns. Tool availability comes from the active profile catalog. This separates classification from conversation continuation, including chats that already contain incorrect refusals. The answer and media-preparation stages still receive the relevant conversation normally.

When a reference image and an enabled image editor are both present, a small classifier first distinguishes an actual edit request from other tasks. A single-image edit goes to structured image planning with the reference, requested aspect and change instruction attached; the broad planner cannot replace it with a text answer or image analysis. The general media preparer is skipped for this route, because rewriting an edit as a complete scene can drop components visible only in the reference. The worker uses the reference-aware prompt upsampler for all images, including diagrams; structured plans remain separate planning artifacts. Other requests, including combined tasks, continue through the ordinary planner. The classifier policy is `assistant/prompts/reference-edit.md`, configured by `prompts.reference_edit`; no topic keywords select this path. Its one model call is recorded in the planning budget and `reference_edit_requested` trace field. This adds one planning call to non-edit turns with an available image, and replaces broad planning and media preparation for single-image edits.

Operator regressions: `tests/integration/test_media_routing_live.py` exercises follow-up edits, intervening explanations, stale tool refusals and topic changes against the live text model without generating media. Run it inside the knowledge container. `tests/browser/test_media_webui.py --image-followup` creates an image, asks an unrelated explanatory question and edits the image in the same authenticated UI chat; it checks reference reuse, progress and the new preview. This browser test consumes GPU time. Review its original and edited PNGs visually; successful routing and rendering alone do not prove editing accuracy.

For a reported failure, `tests/browser/test_media_followup_history.py` accepts a private `MEDIA_TEST_HISTORY` JSON array of role/content messages ending in the user request to retry. It creates a separate test chat, preserving the earlier failed replies, submits the request through the UI and verifies a new image with one reference input. Set `MEDIA_TEST_OUTPUT` to an ignored private directory and optionally `PLAYWRIGHT_CHROMIUM_EXECUTABLE`. It uses `.local/webui-admin.json`; neither source chats nor their messages are changed. Keep private histories and generated outputs outside Git.

Limits: at most two input images (one for video), 10 MiB per encoded file after base64 decoding, 20 megapixels each, static raster images only. Aspect `source` chooses dimensions close to the input ratio within the pixel budget and the model's 32-pixel grid. Image-to-video inputs are resized proportionally and padded when necessary; faces are not stretched and edge subjects are not cropped to fit the grid. Metadata and EXIF are removed from the private working copy. Analysis uses a smaller copy to bound GPU memory; upload a crop when fine details matter. Input files are never published as signed artifacts.

## Files and Responsibilities

- `assistant/plugins/image-analysis/plugin.yaml`, `assistant/plugins/image-generation/plugin.yaml`, `assistant/plugins/video-generation/plugin.yaml`: available capabilities, descriptions for selection, activation.
- `assistant/prompts/planner.md`: general decision when a media request exists.
- `assistant/prompts/image-plan.md`: structured image planning policy; graph schema and rendering rules live in `services/contracts/image_plan.py`.
- `assistant/prompts/media-prepare.md`: dedicated English prompt preparation for other media after routing; preserves requested duration and retry context. It has no access to image pixels.
- `services/knowledge/media_prepare.py`: bounded structured preparation, without changing selected tools or image references.
- `assistant/assistant.yaml`: media deadline and progress texts.
- `services/knowledge/attachments.py`: image references and text-only placeholders.
- `services/media/image_inputs.py`: format, byte and pixel validation without arbitrary network fetches.
- `services/knowledge/routing.py`: typed request; `media_client.py`: asynchronous call, progress and UI output.
- `services/media/models.yaml` and `models.quality.yaml`: concrete models and immutable revisions, steps, image sizes, queue, storage budget and retention time.
- `services/media/flux3.py`: offline full-scene prompt preparation and FLUX 3 generation, including reference images.
- `services/media/quantized_video.py`: cached NF4 experts and token-wise feed-forward memory control.
- `services/media/worker.py`: Diffusers pipelines. A separate process per request releases GPU memory after completion.
- `services/media/app.py`: persistent request queue and signed file access.
- `compose.yaml`: shared-host media service; `deploy/media/compose.yaml`: dedicated media service, GPU, CPU/RAM limits and persistent volumes.
- `deploy/caddy/Caddyfile`: only `/media/*` is passed to the media service. The generation API `/jobs` remains internal.
- `scripts/configure-media.sh`: reproducible build, secure initial configuration, download of pinned weights and start.

Weights live in `kolibri_media_models`; requests, private inputs and artifacts live in `kolibri_media_data`. They are not source-code assets. The dedicated host has a 512 GB boot volume in `storage_premium_perf6` (200 MB/s, 5,000 IOPS) for containers, model weights and derived quantization caches. Keep room for retained rollback models and download caches; FLUX 3 adds both image and prompt-model weights. Disk usage depends on the retained revisions. Text- and image-to-video use separate models; the image-to-video model has two experts and two small acceleration adapters. Exact revision hashes are pinned in the profile and checked by the worker.

The app's private `.env` selects `MEDIA_API_URL`, `MEDIA_UPSTREAM`, and `MEDIA_LOCAL_REPLICAS=0`. Both API calls and `/media/*` artifact requests go to the private worker. `MEDIA_API_URL` is an operator setting, never a user-supplied URL. The media VM has no public IP; its security group accepts SSH and port 8093 only from the application's private NIC. SSH uses the application server as a jump host without copying or forwarding the operator's key. HTTP between services stays on the project network; public browser traffic uses the existing HTTPS gateway.

A quality job can run for up to 3,600 seconds. The chat has a 1,200-second budget and can return a signed, automatically refreshing result page for a job still running. A disconnected chat attempts cancellation. The worker preserves the original signing key and artifact database when migrating, so previous links remain valid until normal expiry.

## Access and Retention

Generation requests run via the authenticated chat. The internal API requires the service token. Files are retrieved via a HMAC-signed link restricted to exactly one request, so that browser image and video elements work without additional API headers. **Whoever receives such a link can open this result until it expires.** The link is not general access to the chat or the generation API.

Links and services/media files, including private input copies and analysis answers, expire by default after 30 days. Original uploads and chat messages in Open WebUI have their own lifetime; deleting a media job does not delete those uploads. Analysis answers are returned only by the authenticated internal job endpoint and chat, with no public analysis URL. An hourly cleanup deletes old completed/failed/cancelled requests including prompts and private worker logs. This does not delete chat histories or general diagnostic logs of the assistant. Old chats can no longer load media afterwards. Download files as needed. Changing keys invalidates existing links. There is no public request list. Signed links are not written to the backend diagnostic log; they are naturally part of the stored chat response.

For image/video generation, when the chat deadline is reached, a link leads to the automatically updated request page. An interrupted backend stream attempts to stop the associated request. Analysis jobs are cancelled if their chat budget expires. The behavior of the stop button depends on whether the UI actually closes the backend stream.

## Operation and Changes

For the dedicated host, from the operator checkout:

```bash
python3 scripts/configure-media-access.py
bash scripts/configure-media-host.sh
bash scripts/ssh-media.sh 'cd /opt/kolibri && sudo docker compose --env-file .env -f deploy/media/compose.yaml ps'
```

The access script copies the existing signing/service credentials over SSH and refuses to overwrite different existing worker configuration. Back up the deployed configuration with `scripts/project-secrets.py backup`. The installer stops the worker while models update; use a maintenance window and drain its queue first. See [deployment](deployment.md#dedicated-media-worker) for provisioning and switching traffic.

Model changes require a profile update, matching pipeline support, pinned downloads and a real GPU check. Plugin descriptions select capabilities; they do not choose weights. Apply description changes through `scripts/assistant-config.sh check` and `apply`.

For shared-host operation, use `scripts/configure-media.sh` on the application VM. Never apply the 40,000 MiB quality profile to the GPU shared with Bienenelfe. Before rolling traffic back, stop the dedicated worker and copy its current `kolibri_media_data` back, preserving the signing key; then remove the remote endpoint settings and restore `MEDIA_LOCAL_REPLICAS=1`.

## Verification

`evaluation/media_quality.py` runs fixed image and motion prompts with seed 42, captures model revisions, runtime and peak GPU allocation, and saves PNG/MP4 artifacts privately. Run it inside the media container, where the service token is already present:

```bash
bash scripts/ssh-media.sh 'cd /opt/kolibri && sudo docker compose --env-file .env -f deploy/media/compose.yaml exec -T media python - --output /data/quality/candidate' < evaluation/media_quality.py
```

Add `--reference /data/quality/candidate/materials.png` to test analysis, editing and animation of a generated image. For a private photo-animation regression, use `--reference /data/private/photo.png --case animation --seconds 10 --prompt-file /data/private/prompt.txt`. Check the encoded duration, all people at the start/middle/end, appearance drift, unwanted actions, camera movement and flicker. Keep photos and results outside Git. Compare outputs visually against the shared-host baseline. Use the same prompts; a fixed seed does not imply identical latent noise across different architectures. Also test uploaded-image editing, image-to-video, image analysis, signed downloads, authentication and chat progress. Do not commit raw operator artifacts or signed links.

### Initial Qwen and Wan deployment observations

These earlier fixed-seed probes used one L40S with Qwen-Image-2512 and FLUX 2 Base editing, before the FLUX 3 update. They provide specific acceptance evidence, not a general benchmark:

| Probe | Visual observation |
|---|---|
| Poster typography | Both requested strings were correct; the shared-host baseline misspelled one word. |
| Teapot and glass | Both profiles produced the requested objects and materials. |
| Bicycle composition | The quality profile omitted unwanted lettering and kept the whole plant visible; the baseline added lettering and cropped the plant. |
| Paper-boat video | The quality profile followed the requested direction and produced more natural-looking water than the 1.3B baseline. |
| Reference edit | The teapot changed from blue to green while largely preserving the cup, background and arrangement. |
| Reference animation | Technical generation succeeded, but the model added an unrequested hand. It failed the strict no-new-objects criterion; controlled animation remains a limitation. |

The first Qwen request took 620 seconds including quantization/cache creation; the next two took 340 and 270 seconds. Peak PyTorch allocation was approximately 34.6 GiB including prompt encoding. The three-second video produced 73 frames at 1280 × 704 and 24 fps in 485 seconds including queue/loading time. These elapsed times are not latency guarantees or an isolated compute-speed comparison. These original acceptance clips were three seconds long and used the earlier video profile.

For API clients, the existing chat endpoint with model ID `STACKIT-Assistent` remains unchanged. Responses contain Markdown images or a `<video>` block and download link. No separate public Images/Videos API is offered. Prefer streaming and a long client timeout for media requests.

### Ten-second reference-video regression

A private seven-person group photo was tested at seed 42 with the I2V A14B profile. The output contained 160 native frames at 1056 × 800 and 16 fps; independent H.264 inspection confirmed exactly 10.0 seconds. Peak PyTorch allocation was 30,945 MiB. The four denoising steps took 429 seconds, excluding loading, prompt encoding and video decoding.

Visual checks at the start, quarter points and end showed substantially less facial deformation and fewer unintended gestures than the previous 5B result. All seven subjects remained present; expressions and head positions still varied. This is a specific regression observation, not an identity-preservation guarantee or a general benchmark. The photo and generated clips remain private and are not repository assets.

The initial ten-second 14B attempt failed at a transient feed-forward allocation. Chunked token-wise MLP evaluation and expandable CUDA segments completed the rerun without lowering resolution, shortening the clip or splitting it into repeated segments. `tests/integration/test_video_memory.py` checks equivalence against unchunked calculations on synthetic tensors.

A second run through the authenticated public chat used the same private photo with a new seed and a German ten-second request. It completed in 571 seconds, emitted live progress, and produced another 160-frame, 1056 × 800, 16 fps clip with exactly 10.0 seconds of encoded duration. The signed result page and H.264 playback passed a browser check. Sampled frames retained all seven subjects with restrained movement; facial expressions and some facial details still changed. The required appearance-preservation classification was subsequently checked separately against the live language model for both preservation and intentional cartoon transformation requests. These checks do not establish facial identity fidelity for other images.

Longer films are available through the active [video-composition extension](video-composition.md): one natural-language request plans and assembles multiple clips into a film of up to sixty seconds. The ten-second limit still applies to each individual model-generated clip.

### Comparing accelerated and standard Wan sampling

`tests/integration/compare_video_profiles.py` runs an operator-only paired GPU comparison inside the existing media image. Reserve the GPU first; do not run it alongside the live media worker. Mount a private reference and an empty output directory, then run:

```bash
python /checks/compare_video_profiles.py \
  --reference /evaluation/reference.jpg \
  --output /evaluation/results --seconds 3
```

The baseline retains the deployed settings. The standard variant removes the LightX2V adapter and uses the upstream Wan example's 40 steps and guidance 3.5. Both retain NF4 compression, the same prompt, reference, seed, frame rate and geometry. This isolates the sampling configuration; it does not compare quantized and full-precision weights. Reports include elapsed time and peak allocated GPU memory. Review frames and playback for subject count, face/detail drift, motion, flicker and instruction following before selecting a default. One photograph and seed do not establish a general quality ranking. Private inputs, logs and outputs must remain outside Git.

Reference settings: [Wan I2V A14B model card](https://huggingface.co/Wan-AI/Wan2.2-I2V-A14B-Diffusers).

The paired three-second group-photo check completed at 1056 × 800, 16 fps and 48 frames in both modes. The deployed four-step mode took 248.6 seconds with 25.7 GiB peak GPU allocation; standard 40-step sampling took 1369.9 seconds with 24.6 GiB peak allocation. Times include loading and encoding, with warmer caches for the second run. Visual review at five timestamps found changing facial details and head positions in both versions, without a convincing preservation advantage for standard sampling. The deployed four-step default was therefore retained. This is a limited acceptance decision for the tested photo and seed, not proof that acceleration never affects quality or that either mode guarantees identity preservation.

### FLUX 3 generation and download access

The dedicated profile selects [FLUX 3 Image Klein](https://huggingface.co/black-forest-labs/flux-3-image-klein) for new images and edits. For images and diagrams, its pinned prompt upsampler expands the request into a complete scene caption and sees the reference images when editing. Both stages run locally and are included in reported job time. Diagram jobs use the same visual-prompt path; their separate plans and the disabled-by-default review experiment are described in [image plans](image-plans.md). The shared-host profile uses the same contract with its configured image model.

The model repository requires an approved Hugging Face account and read token. Store that token in `.local/huggingface.token` with mode 0600, then back it up using `scripts/project-secrets.py backup`. The dedicated installer transfers a temporary root-only copy over SSH, mounts it read-only into the download container, and removes it on exit. Tokens are never embedded in the image or passed to the serving worker. Failed authorization stops installation; it never silently substitutes another model. The profile's explicit download patterns exclude duplicate root checkpoints and alternative quantizations.

The three existing generation probes ran at 1472 × 1104, seed 42. FLUX 3 rendered both requested poster strings correctly, produced the specified teapot/glass materials and object count, and kept the bicycle and plant visible without unwanted lettering. The retained Qwen results also passed these checks; this small sample does not establish a general quality advantage. FLUX 3 was selected for acceptable visual results at substantially lower observed latency and memory use: 224.6 seconds for the first load, then 42.8 and 38.1 seconds, with about 24.8 GiB peak allocation. Earlier Qwen runs took 620, 340 and 270 seconds with about 34.6 GiB peak allocation. Cache and loading conditions differ, so these are operational observations rather than an isolated speed benchmark.

A paired teapot recoloring test used the same reference, instruction and seed. Both models changed the teapot to green and largely preserved the scene. FLUX 3 took 40.3 seconds and FLUX 2 Base took 150.5 seconds at 1024 × 768. Differences in reflections and fine texture remain; this is not pixel-preserving editing.

A second paired edit recolored one wall in a private seven-person group photo. Both variants retained all subjects and the overall arrangement. Visual review favored FLUX 3 for the wall texture and more natural-looking facial detail, although neither preserved every detail exactly. The FLUX 3 run took 183.2 seconds after another model had occupied memory; FLUX 2 took 71.9 seconds. Loading conditions make this pair unsuitable for a speed claim. FLUX 3 is the editing default based on these limited visual checks and the successful object edit; continue checking new subjects and instructions. The input photo and results remain private.

The authenticated browser check supports `python tests/browser/test_media_webui.py --images`: it generates an image from a chat request, uploads that result for a second editing request, and checks progress, rendering, downloads and reference use. Set `MEDIA_TEST_EXPECTED_IMAGE_MODEL` to require a specific backend model. Run only with operator authorization; this creates live chats and GPU jobs.
