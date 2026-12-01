# Images and Videos from the Chat

In the **STACKIT Assistant** profile, Kolibri selects a media extension for matching image analysis, editing and generation requests. Kolibri formulates the visual request; a separate service generates the medium locally on the STACKIT VM. The direct **Kolibri-1.1** profile has no extensions.

Examples:

- "Generate a photorealistic image of a hummingbird in front of a blue flower."
- "Create a three-second video: A red paper airplane glides through a bright room."
- Upload a screenshot: "Explain this screenshot and read the error message."
- Upload a photo: "Replace the background with a forest; preserve the subject."
- Follow up: "Make a three-second video from this image, with a slow camera pan."

The image appears in the chat; the video appears as a playable video. Both have a download link. The chat reports queue, model loading, and actual generation steps. Explanations about image models, scripts, or searching for existing images do not trigger generation.

## Models and Limits

The dedicated worker uses `services/media/models.quality.yaml`. It has its own L40S GPU; Kolibri keeps the two GPUs on the application host. The original shared-host profile remains available in `services/media/models.yaml` for rollback and smaller installations.

| Function | Dedicated quality profile | Shared-host profile |
|---|---|---|
| Text → Image | Qwen-Image-2512, 20B transformer with INT8 weights, 50 steps | FLUX.2 klein 4B, four steps |
| Image → Edited image | FLUX.2 klein Base 4B, 50 steps | FLUX.2 klein 4B, four steps |
| Image → Analysis / OCR | Qwen3-VL-4B-Instruct | Same model |
| Text → Video | Wan 2.2 TI2V 5B, 40 steps | Wan 2.1 T2V 1.3B, 50 steps |
| Image → Video | Wan 2.2 TI2V 5B, 40 steps | Same model at reduced resolution |

Qwen images use the model-card resolutions: 1328 × 1328, 1472 × 1104, or 1104 × 1472. FLUX edits and shared-host images use 1024 × 1024 or 1024 × 768 / 768 × 1024. The quality video profile uses 1280 × 704 or 704 × 1280 at 24 fps (960 × 960 for square video). Videos remain silent, one to five seconds, rounded to the model's 4k+1 frame grid. These are native generation settings, not post-generation upscaling or frame interpolation.

The queue runs one task at a time, with at most three active/waiting tasks. Only the current task's model occupies the GPU; its subprocess exits afterwards. This bounds GPU memory but adds loading time. Qwen's image transformer uses INT8 quantization to leave room for activations on the 48 GB GPU. The dedicated worker has a 40,000 MiB PyTorch allocation budget and 44 GiB container RAM limit. Qwen keeps the quantized transformer on the GPU and moves its text encoder back to CPU after encoding; the other pipelines use model CPU offloading. The first request after a model/library change saves revision-keyed INT8 weights in `kolibri_media_cache`; subsequent requests load that cache instead of quantizing the original transformer again. This cache contains derived public model weights, not user prompts or images, and can be rebuilt. GPU overhead outside the PyTorch allocator is not included in that budget.

The quality profile prioritizes output over speed. More parameters, more steps or higher resolution do not guarantee better results for every prompt. Check object counts, instructions, preservation of reference images, anatomy and temporal consistency; a successful API response is not a quality measure. Exact text, faces, camera movements and physical interactions remain fallible. Video extension and audio are not implemented.

The selected model cards state Apache-2.0. Local execution incurs compute and storage costs but no external inference API fee. Sources: [Qwen-Image-2512](https://huggingface.co/Qwen/Qwen-Image-2512), [FLUX Base](https://huggingface.co/black-forest-labs/FLUX.2-klein-base-4B), [Wan TI2V](https://huggingface.co/Wan-AI/Wan2.2-TI2V-5B-Diffusers), [Qwen3-VL](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct), [Diffusers quantization](https://huggingface.co/docs/diffusers/quantization/bitsandbytes).

## Uploads and Follow-ups

Select **STACKIT Assistant**, reload the page after deployment, then attach a PNG, JPEG or WebP using the chat attachment button, drag-and-drop or clipboard paste. Ask what to analyze, change or animate. The direct **Kolibri-1.1** profile remains text-only.

The managed profile enables Open WebUI's **vision** capability. This controls image uploads; the separate native Open WebUI image-generation/editing switches are not used by these plugin adapters. Open WebUI checks access to uploaded files and converts them to data URIs before forwarding the chat request. Kolibri sees attachment markers, not image bytes. The router selects a task-specific local model. Images do not enter the document retrieval index through this workflow.

The most recent uploaded image batch or generated image in the supplied chat history is the available reference. A new upload replaces older references. A follow-up uses that image only when the router sets `use_image: true`; unrelated text questions retain the ordinary route. Two operations in one turn share the incoming reference, so request chained editing and animation in separate turns. Old images outside the bounded conversation window must be attached again.

Limits: at most two input images (one for video), 10 MiB per encoded file after base64 decoding, 20 megapixels each, static raster images only. Aspect `source` follows the input ratio within output resolution limits and rounds dimensions to multiples of 32. Metadata and EXIF are removed from the private working copy. Analysis uses a smaller copy to bound GPU memory; upload a crop when fine details matter. Input files are never published as signed artifacts.

## Files and Responsibilities

- `assistant/plugins/image-analysis/plugin.yaml`, `assistant/plugins/image-generation/plugin.yaml`, `assistant/plugins/video-generation/plugin.yaml`: available capabilities, descriptions for selection, activation.
- `assistant/prompts/planner.md`: general decision when a media request exists.
- `assistant/assistant.yaml`: media deadline and progress texts.
- `services/knowledge/attachments.py`: image references and text-only placeholders.
- `services/media/image_inputs.py`: format, byte and pixel validation without arbitrary network fetches.
- `services/knowledge/routing.py`: typed request; `media_client.py`: asynchronous call, progress and UI output.
- `services/media/models.yaml` and `models.quality.yaml`: concrete models and immutable revisions, steps, image sizes, queue, storage budget and retention time.
- `services/media/worker.py`: Diffusers pipelines. A separate process per request releases GPU memory after completion.
- `services/media/app.py`: persistent request queue and signed file access.
- `compose.yaml`: shared-host media service; `deploy/media/compose.yaml`: dedicated media service, GPU, CPU/RAM limits and persistent volumes.
- `deploy/caddy/Caddyfile`: only `/media/*` is passed to the media service. The generation API `/jobs` remains internal.
- `scripts/configure-media.sh`: reproducible build, secure initial configuration, download of pinned weights and start.

Weights live in `kolibri_media_models`; requests, private inputs and artifacts live in `kolibri_media_data`. They are not source-code assets. The dedicated host has a 512 GB boot volume in `storage_premium_perf6` (200 MB/s, 5,000 IOPS) for containers and approximately 110 GB of model weights. Text- and image-to-video share one download. Exact revision hashes are pinned in the profile and checked by the worker.

The app's private `.env` selects `MEDIA_API_URL`, `MEDIA_UPSTREAM`, and `MEDIA_LOCAL_REPLICAS=0`. Both API calls and `/media/*` artifact requests go to the private worker. `MEDIA_API_URL` is an operator setting, never a user-supplied URL. The media VM has no public IP; its security group accepts SSH and port 8093 only from the application's private NIC. SSH uses the application server as a jump host without copying or forwarding the operator's key. HTTP between services stays on the project network; public browser traffic uses the existing HTTPS gateway.

A quality job can run for up to 1,800 seconds. The chat has a 1,200-second budget and can return a signed, automatically refreshing result page for a job still running. A disconnected chat attempts cancellation. The worker preserves the original signing key and artifact database when migrating, so previous links remain valid until normal expiry.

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

For shared-host operation, use `scripts/configure-media.sh` on the application VM. Never apply the 40,000 MiB quality profile to the GPU shared with Kolibri. Before rolling traffic back, stop the dedicated worker and copy its current `kolibri_media_data` back, preserving the signing key; then remove the remote endpoint settings and restore `MEDIA_LOCAL_REPLICAS=1`.

## Verification

`evaluation/media_quality.py` runs fixed image and motion prompts with seed 42, captures model revisions, runtime and peak GPU allocation, and saves PNG/MP4 artifacts privately. Run it inside the media container, where the service token is already present:

```bash
bash scripts/ssh-media.sh 'cd /opt/kolibri && sudo docker compose --env-file .env -f deploy/media/compose.yaml exec -T media python - --output /data/quality/candidate' < evaluation/media_quality.py
```

Add `--reference /data/quality/candidate/materials.png` to test analysis, editing and animation of a generated image. Compare outputs visually against the shared-host baseline. Use the same prompts; a fixed seed does not imply identical latent noise across different architectures. Also test uploaded-image editing, image-to-video, image analysis, signed downloads, authentication and chat progress. Do not commit raw operator artifacts or signed links.

### Deployment observations

The fixed-seed probes on December 1, 2026 used one L40S for the quality profile. They provide specific acceptance evidence, not a general benchmark:

| Probe | Visual observation |
|---|---|
| Poster typography | Both requested strings were correct; the shared-host baseline misspelled one word. |
| Teapot and glass | Both profiles produced the requested objects and materials. |
| Bicycle composition | The quality profile omitted unwanted lettering and kept the whole plant visible; the baseline added lettering and cropped the plant. |
| Paper-boat video | The quality profile followed the requested direction and produced more natural-looking water than the 1.3B baseline. |
| Reference edit | The teapot changed from blue to green while largely preserving the cup, background and arrangement. |
| Reference animation | Technical generation succeeded, but the model added an unrequested hand. It failed the strict no-new-objects criterion; controlled animation remains a limitation. |

The first Qwen request took 620 seconds including quantization/cache creation; the next two took 340 and 270 seconds. Peak PyTorch allocation was approximately 34.6 GiB including prompt encoding. The three-second video produced 73 frames at 1280 × 704 and 24 fps in 485 seconds including queue/loading time. These elapsed times are not latency guarantees or an isolated compute-speed comparison. The acceptance clips were three seconds long; the API also permits longer clips within its configured limits.

For API clients, the existing chat endpoint with model ID `STACKIT-Assistent` remains unchanged. Responses contain Markdown images or a `<video>` block and download link. No separate public Images/Videos API is offered. Prefer streaming and a long client timeout for media requests.
