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
                sequence = (
                    spec.kind == "video"
                    and not spec.use_video
                    and (spec.sequence or spec.seconds > 10 or spec.scene_count > 1)
                )
                if sequence:
                    from media_prepare import scene_requirements

                    options = config.options("video_composition")
                    if not options:
                        parts.append(
                            "The video composition extension is disabled for this profile; no shortened film was generated."
                        )
                        continue
                    count, minimum = scene_requirements(spec, options)
                    if spec.seconds > options.max_seconds:
                        parts.append(
                            f"Composed films currently support up to {options.max_seconds} seconds. The requested duration was not shortened."
                        )
                        continue
                    if not minimum <= count <= min(options.max_scenes, spec.seconds):
                        parts.append(
                            "The requested scene count cannot fit this duration and transition within the configured limits. Please choose a different duration or scene count; no partial film was generated."
                        )
                        continue
                    if len(spec.scenes) != count:
                        parts.append(
                            "The scene plan could not be completed. Please retry the film request; no video generation was started."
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
                    state=f"I am creating your {spec.seconds}-second film from {len(spec.scenes)} scenes, then assembling the final video."
                    if sequence
                    else "I am starting image analysis."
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
                        "image_plan": spec._image_plan.model_dump() if spec._image_plan else None,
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
                        "reviewing_image": "I am checking the image against its plan.",
                        "image_retry": "The visual check found a mismatch. I am making one correction attempt.",
                        "preparing_model": "I am preparing the model cache for future requests. This is only needed after a model update.",
                        "encoding_prompt": "The media model is processing the visual description.",
                        "generating": "The media model is computing the first generation step.",
                        "analyzing": "I am examining the image and reading visible text.",
                        "speech_loading": "I am loading the speech model.",
                        "speech_generating": "I am generating the spoken audio.",
                        "music_loading": "I am loading the music model.",
                        "music_generating": "I am generating the music.",
                        "editing": "I am assembling the scenes and transitions into the finished film.",
                        "mixing": "I am balancing the audio tracks and assembling the final file.",
                        "saving": "I am saving the generated media.",
                        "finished": "Generation is finishing.",
                    }.get(stage, "The media is being generated.")
                    if total and stage == "denoising":
                        state = f"Generating media: step {step} of {total}."
                    if progress.get("scene") and progress.get("scenes"):
                        label = "Part" if spec.continuity == "continue" else "Scene"
                        state = f"{label} {progress['scene']} of {progress['scenes']}: " + state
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
                        if job.get("plan_url"):
                            parts.append(f"[Download image plan (JSON)]({job['plan_url']})")
                        if review := meta.get("review"):
                            if review["status"] == "pass":
                                parts.append(
                                    "Automated visual check: passed. This is a model assessment, not a guarantee of diagram correctness."
                                )
                            else:
                                parts.append(
                                    "The image was generated, but its visual check "
                                    + (
                                        "found mismatches"
                                        if review["status"] == "fail"
                                        else "could not confirm all requirements"
                                    )
                                    + ". Please review it before use."
                                )
                                parts.extend(
                                    "- " + observation
                                    for observation in dict.fromkeys(
                                        c["observation"]
                                        for c in review["checks"]
                                        if c["verdict"] != "pass"
                                    )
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
