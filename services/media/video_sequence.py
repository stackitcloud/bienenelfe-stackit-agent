"""Bounded scene execution and frame-exact CPU editing of one finished film."""

import json
import math
import shutil
import subprocess
import sys
import time
from pathlib import Path


def plan_frames(seconds, count, fps, clip_seconds, transition, fade_seconds):
    overlap = round(fade_seconds * fps) if transition == "fade" else 0
    target = seconds * fps
    if count < 2 or count > seconds or transition not in ("cut", "fade"):
        raise ValueError("Choose at least two scenes and at least one second per scene.")
    total = target + (count - 1) * overlap
    each, remainder = divmod(total, count)
    frames = [each + int(i < remainder) for i in range(count)]
    if max(frames) > clip_seconds * fps or min(frames) <= overlap:
        raise ValueError(
            "The requested scene count cannot fit the duration and transitions into short clips."
        )
    return frames, overlap


def write_progress(directory, **values):
    p = directory / "progress.tmp"
    p.write_text(json.dumps({**values, "updated": time.time()}))
    p.replace(directory / "progress.json")


def assemble(paths, output, frames, overlap, fps, width, height):
    command = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-filter_complex_threads", "1"]
    filters = []
    for i, (path, count) in enumerate(zip(paths, frames, strict=True)):
        command += ["-i", str(path)]
        filters.append(
            f"[{i}:v]fps={fps},scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p,"
            f"trim=end_frame={count},settb=AVTB,setpts=PTS-STARTPTS[v{i}]"
        )
    if overlap:
        label = "v0"
        elapsed = frames[0]
        for i in range(1, len(paths)):
            next_label = f"f{i}"
            filters.append(
                f"[{label}][v{i}]xfade=transition=fade:duration={overlap / fps}:"
                f"offset={(elapsed - overlap) / fps}[{next_label}]"
            )
            elapsed += frames[i] - overlap
            label = next_label
    else:
        filters.append(
            "".join(f"[v{i}]" for i in range(len(paths))) + f"concat=n={len(paths)}:v=1:a=0[edited]"
        )
        label = "edited"
    command += [
        "-filter_complex",
        ";".join(filters),
        "-map",
        f"[{label}]",
        "-an",
        "-r",
        str(fps),
        "-frames:v",
        str(sum(frames) - overlap * (len(paths) - 1)),
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "18",
        "-threads",
        "4",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(output),
    ]
    subprocess.run(command, check=True)


def run_sequence(directory, job, config):
    from model_config import model_kind

    settings = config["video_sequence"]
    spec = config[model_kind("video", bool(job.get("input_count")), config)]
    fps = spec["fps"]
    frames, overlap = plan_frames(
        job["seconds"],
        len(job["scenes"]),
        fps,
        spec["max_seconds"],
        job["transition"],
        settings["fade_seconds"],
    )
    paths, reports = [], []
    for index, (prompt, count) in enumerate(zip(job["scenes"], frames, strict=True)):
        clip = directory / f"scene-{index + 1:02d}"
        clip.mkdir(mode=0o700)
        has_image = bool(job.get("input_count"))
        if job["continuity"] == "continue" and index:
            subprocess.run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-y",
                    "-i",
                    str(paths[-1]),
                    "-vf",
                    f"select=eq(n\\,{max(0, math.floor(frames[index - 1] / fps * reports[-1]['fps']) - 1)})",
                    "-frames:v",
                    "1",
                    str(clip / "input-0.png"),
                ],
                check=True,
            )
            has_image = True
        elif has_image:
            shutil.copyfile(directory / "input-0.png", clip / "input-0.png")
        request = {
            **job,
            "sequence": False,
            "scenes": [],
            "prompt": prompt,
            "seconds": math.ceil(count / fps),
            "input_count": int(has_image),
            "seed": (job["seed"] + index) % 2147483648,
        }
        # Inputs keep their dimensions across scenes; assembly also normalizes
        # fps/resolution when a continuation switches from text to image conditioning.
        (clip / "request.json").write_text(json.dumps(request))
        write_progress(directory, stage="loading", scene=index + 1, scenes=len(frames))
        with (clip / "worker.log").open("w") as log:
            process = subprocess.Popen(
                [sys.executable, "/app/worker.py", str(clip)], stdout=log, stderr=log
            )
            while process.poll() is None:
                try:
                    progress = json.loads((clip / "progress.json").read_text())
                    progress.pop("updated", None)
                    write_progress(directory, **progress, scene=index + 1, scenes=len(frames))
                except (OSError, ValueError):
                    pass
                time.sleep(1)
            if process.returncode:
                raise RuntimeError(f"Scene {index + 1} generation failed")
        reports.append(json.loads((clip / "result.json").read_text()))
        paths.append(clip / "result.mp4")
    first = reports[0]
    write_progress(directory, stage="editing", scene=len(frames), scenes=len(frames))
    assemble(paths, directory / "silent.mp4", frames, overlap, fps, first["width"], first["height"])
    # Verify the edited timeline rather than trusting only the planned duration.
    from audio_mix import duration

    if abs(duration(directory / "silent.mp4") - job["seconds"]) > 1 / fps:
        raise RuntimeError("The assembled video does not match the requested duration")
    return {
        "width": first["width"],
        "height": first["height"],
        "fps": fps,
        "frames": job["seconds"] * fps,
        "duration_seconds": job["seconds"],
        "mime": "video/mp4",
        "model": first["model"],
        "revision": first["revision"],
        "sequence": True,
        "scene_count": len(frames),
        "transition": job["transition"],
        "transition_seconds": overlap / fps,
        "continuity": job["continuity"],
        "scene_frames": frames,
        "scene_results": reports,
        "has_audio": False,
    }
