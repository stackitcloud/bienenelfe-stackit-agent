"""Invoke selected media adapters; preserve real progress and return UI-native media."""

import asyncio, html, json, os, time
import httpx
import runtime_config as config
from progress import report
from attachments import references, video_reference

MEDIA_API_URL = os.environ.get("MEDIA_API_URL", "http://media:8093").rstrip("/")


async def generate(payload, route, trace, backend):
    from orchestrator import response

    started = time.monotonic()
    parts = []
    jobs = []
    trace["media_jobs"] = []
    trace["counts"]["media_jobs"] = 0
    if not route.media:
        return response(
            payload,
            "Please describe the image, video, speech or music you want me to create.",
            trace,
        )
    inputs = references(payload.get("messages", []), config.current().settings.limits.history_turns)
    headers = {"Authorization": "Bearer " + backend.TOKEN}
    budget = config.current().settings.runtime.media_deadline_seconds - 30
    async with httpx.AsyncClient(timeout=15) as client:
        try:
            for spec in route.media:
                if spec.kind == "video" and spec.seconds > 10:
                    parts.append(
                        f"You requested {spec.seconds} seconds. This worker supports videos up to 10 seconds. Please choose a shorter duration; no shortened video was generated."
                    )
                    continue
                capability = config.capability(
                    "image_analysis" if spec.kind == "analysis" else spec.kind + "_generation"
                )
                if capability is None:
                    parts.append("The requested media extension is unavailable for this profile.")
                    continue
                needed = [
                    ("speech_generation", spec.speech_text),
                    ("music_generation", spec.music_prompt),
                ]
                if any(value and config.capability(kind) is None for kind, value in needed):
                    parts.append("A requested audio extension is unavailable for this profile.")
                    continue
                if spec.kind == "music" and spec.seconds > 120:
                    parts.append(
                        "Music currently supports up to 120 seconds; the request was not shortened."
                    )
                    continue
                reference = (
                    video_reference(
                        payload.get("messages", []), config.current().settings.limits.history_turns
                    )
                    if spec.use_video
                    else ""
                )
                if spec.use_video and not reference:
                    parts.append(
                        "Please first generate a video in this chat, then ask me to add its soundtrack. External videos and video uploads are not supported yet."
                    )
                    continue
                use_image = spec.use_image or spec.kind == "analysis"
                if use_image and not inputs:
                    parts.append("Please upload an image to analyze, edit or animate.")
                    continue
                await report(
                    "media",
                    state="I am starting image analysis."
                    if spec.kind == "analysis"
                    else "I am starting image generation."
                    if spec.kind == "image"
                    else "I am generating the spoken text."
                    if spec.kind == "speech"
                    else f"I am generating {spec.seconds} seconds of music."
                    if spec.kind == "music"
                    else "I am adding the requested soundtrack to the existing video."
                    if spec.use_video
                    else f"I am starting a {spec.seconds}-second video. Longer clips can take substantially longer to generate."
                    + (
                        " Facial appearance can still change; preservation is not guaranteed."
                        if use_image
                        else ""
                    ),
                )
                result = await client.post(
                    MEDIA_API_URL + "/jobs",
                    json={
                        **spec.model_dump(exclude={"use_image", "use_video"}),
                        "images": inputs if use_image else [],
                        "video_reference": reference,
                    },
                    headers=headers,
                )
                if result.status_code != 202:
                    detail = result.json().get("detail", "Media service unavailable")
                    parts.append("The media job could not be started: " + str(detail))
                    continue
                job = result.json()
                jobs.append(job)
                trace["counts"]["media_jobs"] += 1
                last = None
                while (
                    job["status"] in ("queued", "running") and time.monotonic() - started < budget
                ):
                    progress = job.get("progress", {})
                    stage = progress.get("stage", "queued")
                    step = progress.get("step", 0)
                    total = progress.get("total", 0)
                    state = {
                        "queued": "The media job is waiting for a free generation slot.",
                        "loading": "I am loading the media model.",
                        "preparing_model": "I am preparing the model cache for future requests. This is only needed after a model update.",
                        "encoding_prompt": "The media model is processing the visual description.",
                        "generating": "The media model is computing the first generation step.",
                        "analyzing": "I am examining the image and reading visible text.",
                        "speech_loading": "I am loading the speech model.",
                        "speech_generating": "I am generating the spoken audio.",
                        "music_loading": "I am loading the music model.",
                        "music_generating": "I am generating the music.",
                        "mixing": "I am balancing the audio tracks and assembling the final file.",
                        "saving": "I am saving the generated media.",
                        "finished": "Generation is finishing.",
                    }.get(stage, "The media is being generated.")
                    if total and stage == "denoising":
                        state = f"Generating media: step {step} of {total}."
                    if state != last:
                        await report("media", state=state)
                        last = state
                    await asyncio.sleep(2)
                    result = await client.get(MEDIA_API_URL + "/jobs/" + job["id"], headers=headers)
                    result.raise_for_status()
                    job = result.json()
                # Never put scoped read tokens into the diagnostic log.
                trace["media_jobs"].append(
                    {k: job.get(k) for k in ("id", "kind", "status", "result", "error")}
                )
                if job["status"] == "completed":
                    if spec.kind == "analysis":
                        parts.append(job["answer"])
                        continue
                    url = job["file_url"]
                    download = job["download_url"]
                    meta = job["result"]
                    if spec.kind == "image":
                        parts.append(
                            f"![Generated image]({url})\n\n[Download image]({download}) · {meta.get('model', 'Image model').split('/')[-1]} · {meta['width']} × {meta['height']} pixels"
                        )
                    elif spec.kind in ("speech", "music"):
                        parts.append(
                            f"<audio>\n{html.escape(url, quote=False)}\n</audio>\n\n[Download audio]({download}) · {meta.get('model', 'Audio model').split('/')[-1]} · {meta['duration_seconds']:.1f} seconds"
                        )
                    else:
                        audio_label = "with audio" if meta.get("has_audio") else "no audio"
                        parts.append(
                            f"<video>\n{html.escape(url, quote=False)}\n</video>\n\n[Download video]({download}) · {meta.get('model', 'Wan').split('/')[-1]} · {meta['width']} × {meta['height']} pixels · {meta['duration_seconds']:.1f} seconds · {audio_label}"
                        )
                elif job["status"] == "cancelled":
                    parts.append("The media job was cancelled.")
                elif job["status"] == "failed":
                    parts.append(
                        "Media generation failed. "
                        + (job.get("error") or "")
                        + (
                            f"\n\n[View job status]({job['view_url']})"
                            if job.get("view_url")
                            else ""
                        )
                    )
                else:
                    if job.get("view_url"):
                        parts.append(
                            "Generation is still running in the background. "
                            + f"[View job and result]({job['view_url']}). The status page refreshes automatically."
                        )
                    else:
                        await client.post(
                            MEDIA_API_URL + "/jobs/" + job["id"] + "/cancel", headers=headers
                        )
                        parts.append("Image analysis exceeded its time budget. Please try again.")
        except httpx.HTTPError:
            parts.append("The connection to the media service was interrupted.")
            for job in jobs:
                if job.get("view_url"):
                    parts.append(f"[View job and result]({job['view_url']}).")
        except asyncio.CancelledError:
            for job in jobs:
                try:
                    await asyncio.shield(
                        client.post(
                            MEDIA_API_URL + "/jobs/" + job["id"] + "/cancel", headers=headers
                        )
                    )
                except Exception:
                    pass
            raise
    trace["elapsed_seconds"] = round(time.monotonic() - started, 2)
    backend.log.info("Media turn %s", json.dumps(trace, ensure_ascii=False))
    with (backend.DATA / "bounded-turns.jsonl").open("a") as f:
        f.write(json.dumps(trace, ensure_ascii=False) + "\n")
    return response(payload, "\n\n".join(parts), trace)
