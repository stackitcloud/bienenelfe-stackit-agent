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

| Function | Model | Default |
|---|---|---|
| Text → Image | black-forest-labs/FLUX.2-klein-4B | PNG, 1024 × 1024, four steps |
| Image → Analysis / OCR | Qwen/Qwen3-VL-4B-Instruct | Up to two images, bounded to 786,432 pixels each for inference, up to 1,200 answer tokens |
| Image → Edited image | black-forest-labs/FLUX.2-klein-4B | One or two references, PNG, four steps |
| Image → Video | Wan-AI/Wan2.2-TI2V-5B-Diffusers | One starting image, MP4, approximately 480p, 16 fps, 40 steps |
| Text → Video | Wan-AI/Wan2.1-T2V-1.3B-Diffusers | MP4, 832 × 480, approx. three seconds, 16 fps, 50 steps, no audio |

Landscape and portrait are possible. Video requests allow one to five seconds; the frame count is rounded to the model's required 4k+1 grid. Up to two media per chat response, maximum three running/waiting requests in total. The quality of short videos can fluctuate, especially with text, precise movements, and multiple objects. Video extension and audio generation are not implemented. Image edits are generative: exact text, faces and layout may change. Vision answers may miss small text or infer details incorrectly; they are not authoritative measurements.

All four model cards state Apache-2.0. No external API fee is incurred for local generation; STACKIT compute time and storage remain chargeable. References: [FLUX model card](https://huggingface.co/black-forest-labs/FLUX.2-klein-4B), [Wan model card](https://huggingface.co/Wan-AI/Wan2.1-T2V-1.3B), [Diffusers-Wan](https://huggingface.co/docs/diffusers/api/pipelines/wan), [Qwen3-VL](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct), [Wan TI2V](https://huggingface.co/Wan-AI/Wan2.2-TI2V-5B-Diffusers).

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
- `services/media/models.yaml`: concrete models and immutable revisions, steps, image sizes, queue, storage budget and retention time.
- `services/media/worker.py`: Diffusers pipelines. A separate process per request releases GPU memory after completion.
- `services/media/app.py`: persistent request queue and signed file access.
- `compose.yaml`: service `media`, GPU 0, CPU/RAM limits and persistent volumes.
- `deploy/caddy/Caddyfile`: only `/media/*` is passed to the media service. The generation API `/jobs` remains internal.
- `scripts/configure-media.sh`: reproducible build, secure initial configuration, download of pinned weights and start.

The initial installation downloads approximately 83 GiB of weights (15 GiB FLUX, 27 GiB Wan T2V, 8.3 GiB Qwen VL and 32 GiB Wan TI2V) and can temporarily heavily load the data carrier. The downloader uses sequential writing according to [Hugging Face documentation](https://huggingface.co/docs/huggingface_hub/en/package_reference/environment_variables#hf_xet_reconstruct_write_sequentially).

Model weights are located in the Docker volume `kolibri_media_models`, requests/files in `kolibri_media_data`. They do not belong in the source archive. On the VM, the source code is stored under `/opt/kolibri/services/media`. The key file `/opt/kolibri/.secrets/media.env` remains exclusively on the server.

Kolibri remains loaded. Media are generated serially on GPU 0, with CPU offloading and a PyTorch GPU allocation budget of 18,000 MiB. This budget limits the PyTorch allocator, not all CUDA overheads. Other GPU usage can affect runtime. On the first call after a restart or with an empty file cache, reading the large weights can take several minutes; this depends significantly on data carrier performance. A request may run for a maximum of 900 seconds. For media, the chat extends its processing deadline to 1,200 seconds; the UI backend waits up to 1,800 seconds. Normal text requests retain their previous limits.

## Access and Retention

Generation requests run via the authenticated chat. The internal API requires the service token. Files are retrieved via a HMAC-signed link restricted to exactly one request, so that browser image and video elements work without additional API headers. **Whoever receives such a link can open this result until it expires.** The link is not general access to the chat or the generation API.

Links and services/media files, including private input copies and analysis answers, expire by default after 30 days. Original uploads and chat messages in Open WebUI have their own lifetime; deleting a media job does not delete those uploads. Analysis answers are returned only by the authenticated internal job endpoint and chat, with no public analysis URL. An hourly cleanup deletes old completed/failed/cancelled requests including prompts and private worker logs. This does not delete chat histories or general diagnostic logs of the assistant. Old chats can no longer load media afterwards. Download files as needed. Changing keys invalidates existing links. There is no public request list. Signed links are not written to the backend diagnostic log; they are naturally part of the stored chat response.

For image/video generation, when the chat deadline is reached, a link leads to the automatically updated request page. An interrupted backend stream attempts to stop the associated request. Analysis jobs are cancelled if their chat budget expires. The behavior of the stop button depends on whether the UI actually closes the backend stream.

## Operation and Changes

On the VM:

```sh
cd /opt/kolibri
sudo bash scripts/configure-media.sh
sudo docker compose ps media
sudo docker compose logs --tail=50 media
```

The installation script stops the media service before a model update; running media requests are terminated in the process. Kolibri is not restarted.

Model/pipeline changes: `models.yaml` and, if applicable, adapter code must be changed, models deployed with the script, service rebuilt/restarted, and a real test performed. Changes to descriptions/activation occur like other plugins via `scripts/assistant-config.sh check` and `apply`. To deactivate a capability, set `enabled: false` in the respective plugin and apply the configuration.

A change of only the plugin model designation does not load other weights: `services/media/models.yaml` is decisive for execution.

For API clients, the same chat endpoint with model ID `STACKIT-Assistent` remains usable. The response contains Markdown for images or a multi-line `<video>` block with signed URL plus download link; other clients must represent this output format accordingly. No additional public OpenAI Images/Videos API is offered. For long media requests, prefer streaming and set a sufficient client timeout.

## Verification and limitations

See [quality checks](quality.md) for the automated and browser suites. Local GPU memory is bounded, but initial model reads can dominate latency: a measured first image-to-video run took about ten minutes. Precise motion is not guaranteed. Image analysis and source research can be combined in separate turns: first read the screenshot, then research the resulting textual findings.
