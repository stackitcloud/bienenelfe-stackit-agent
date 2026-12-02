"""Execute a complete media request with one GPU stage at a time."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path
import yaml
from audio_mix import duration, mix
from gpu_health import gpu_available, UNAVAILABLE


def run(directory):
    if not gpu_available():
        raise ValueError(UNAVAILABLE)
    job = json.loads((directory / "request.json").read_text())
    settings = yaml.safe_load(Path(os.environ.get("MEDIA_CONFIG", "/app/models.yaml")).read_text())
    if (
        settings.get("diagram_review", False)
        and job["kind"] == "image"
        and (job.get("image_plan") or {}).get("representation") == "diagram"
    ):
        from image_review import run as planned_image

        planned_image(directory, job)
        return
    sound = bool(job.get("speech_text") or job.get("music_prompt"))
    video = job["kind"] == "video"
    meta = {}
    if job["kind"] in ("image", "video", "analysis"):
        if job.get("sequence"):
            from video_sequence import run_sequence

            meta = run_sequence(directory, job, settings)
            if not sound:
                (directory / "silent.mp4").rename(directory / "result.mp4")
                (directory / "result.json").write_text(json.dumps(meta))
                return
        elif job.get("video_reference"):
            meta = json.loads((directory / "reference.json").read_text())
        else:
            subprocess.run([sys.executable, "/app/worker.py", str(directory)], check=True)
            if not sound:
                return
            meta = json.loads((directory / "result.json").read_text())
            (directory / "result.json").unlink()
            (directory / "result.mp4").rename(directory / "silent.mp4")
    seconds = meta["duration_seconds"] if video else job["seconds"]
    stages = {}
    for kind in ("speech", "music"):
        if not job.get("speech_text" if kind == "speech" else "music_prompt"):
            continue
        (directory / "audio-duration.txt").write_text(str(seconds))
        subprocess.run(
            ["/opt/audio/bin/python", "/app/audio_worker.py", str(directory), kind], check=True
        )
        stages[kind] = json.loads((directory / (kind + ".json")).read_text())
        if kind == "speech" and job["kind"] == "speech":
            seconds = duration(directory / "speech.wav")
            if seconds > settings["speech"]["max_seconds"]:
                raise ValueError(
                    "The generated speech exceeds the supported duration. Please use a shorter text."
                )
    (directory / "progress.json").write_text(json.dumps(dict(stage="mixing", updated=time.time())))
    mix(directory, seconds, settings["audio_mix"], video=video)
    meta.update(
        audio=stages,
        has_audio=True,
        duration_seconds=duration(directory / ("result.mp4" if video else "result.wav")),
    )
    if not video:
        meta.update(model=stages[job["kind"]]["model"], mime="audio/wav", sample_rate=48000)
    (directory / "result.json").write_text(json.dumps(meta))
    (directory / "progress.json").write_text(
        json.dumps(dict(stage="finished", updated=time.time()))
    )


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    try:
        run(directory)
    except ValueError as exc:
        # Only operator-authored validation messages, never model/runtime tracebacks.
        (directory / "error.txt").write_text(str(exc))
        raise
