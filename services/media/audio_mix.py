"""CPU-only audio validation and soundtrack assembly; never cut spoken words."""

import json
import subprocess
from pathlib import Path


def duration(path):
    value = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)]
    )
    return float(json.loads(value)["format"]["duration"])


def mix(directory, seconds, settings, video=False):
    directory = Path(directory)
    speech, music = directory / "speech.wav", directory / "music.wav"
    command = ["ffmpeg", "-nostdin", "-v", "error", "-y"]
    chains, labels = [], []
    if video:
        command += ["-i", str(directory / "silent.mp4")]
    offset = int(video)
    if speech.exists():
        spoken = duration(speech)
        speed = max(1.0, spoken / seconds)
        if speed > 1.15:
            raise ValueError(
                "The spoken text is too long for the video/audio duration. Please request a shorter narration; no words were cut."
            )
        command += ["-i", str(speech)]
        tempo = f"atempo={speed:.6f}," if speed > 1 else ""
        chains.append(f"[{offset}:a]{tempo}apad,atrim=duration={seconds},aresample=48000[voice]")
        labels.append("[voice]")
        offset += 1
    if music.exists():
        command += ["-i", str(music)]
        gain = settings["music_gain_with_speech"] if speech.exists() else settings["music_gain"]
        fade = min(settings["fade_seconds"], seconds / 4)
        chains.append(
            f"[{offset}:a]volume={gain},apad,atrim=duration={seconds},afade=t=in:d={fade},afade=t=out:st={seconds - fade}:d={fade},aresample=48000[music]"
        )
        labels.append("[music]")
    if not labels:
        raise ValueError("No soundtrack was requested")
    chains.append(
        "".join(labels)
        + f"amix=inputs={len(labels)}:normalize=0,apad=pad_dur=0.005,alimiter=limit=0.95:level=0,atrim=start=0.005,asetpts=PTS-STARTPTS,apad,atrim=duration={seconds}[out]"
    )
    command += ["-filter_complex", ";".join(chains)]
    if video:
        command += [
            "-map",
            "0:v:0",
            "-map",
            "[out]",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
        ]
    else:
        command += ["-map", "[out]", "-c:a", "pcm_s16le"]
    command += ["-t", str(seconds), str(directory / ("result.mp4" if video else "result.wav"))]
    subprocess.run(command, check=True)
