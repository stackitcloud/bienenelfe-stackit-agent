"""Private GPU acceptance probes; run inside the deployed media container."""

import argparse
import json
import os
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", choices=("speech", "music", "song"), required=True)
    parser.add_argument("--seconds", type=int, default=30)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    args.output.mkdir(parents=True, exist_ok=True)
    base = "http://127.0.0.1:8093"
    headers = {
        "Authorization": "Bearer " + os.environ["SERVICE_TOKEN"],
        "Content-Type": "application/json",
    }

    def call(path, body=None):
        request = urllib.request.Request(
            base + path,
            headers=headers,
            data=json.dumps(body).encode() if body is not None else None,
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)

    payload = dict(
        kind="speech" if args.case == "speech" else "music",
        prompt="Audio quality acceptance",
        seconds=args.seconds,
        seed=42,
    )
    if args.case == "speech":
        payload.update(
            speech_text="Willkommen bei unserem gemeinsamen Test. Sprache und Musik entstehen direkt auf unserer eigenen Infrastruktur.",
            speech_language="German",
            speech_voice="Ryan",
        )
    else:
        payload.update(
            music_prompt="Gentle acoustic piano with warm sustained chords and a simple peaceful melody, instrumental, no vocals"
        )
        if args.case == "song":
            payload.update(
                music_prompt="Cheerful German pop song with acoustic guitar and light percussion",
                music_lyrics="[Verse]\nHeute scheint die Sonne, wir gehen hinaus.\nZusammen wird es heller, wir fühlen uns zu Haus.",
            )
    (args.output / "request.json").write_text(json.dumps(payload))
    start = time.monotonic()
    job = call("/jobs", payload)
    (args.output / "job.json").write_text(json.dumps(job))
    last = None
    try:
        while job["status"] in ("queued", "running"):
            stage = job.get("progress", {}).get("stage", job["status"])
            if stage != last:
                print(args.case, round(time.monotonic() - start), stage, flush=True)
                last = stage
            if time.monotonic() - start > 1800:
                call("/jobs/" + job["id"] + "/cancel", {})
                raise TimeoutError("Audio probe exceeded its deadline")
            time.sleep(2)
            job = call("/jobs/" + job["id"])
    finally:
        (args.output / "job.json").write_text(json.dumps(job))
    assert job["status"] == "completed", job.get("error")
    url = urlsplit(job["file_url"])
    with urllib.request.urlopen(base + url.path + "?" + url.query, timeout=30) as response:
        (args.output / "result.wav").write_bytes(response.read())
    from audio_mix import duration

    actual = duration(args.output / "result.wav")
    if args.case != "speech":
        assert abs(actual - args.seconds) < 0.02, actual
    report = dict(
        case=args.case, elapsed_seconds=round(time.monotonic() - start, 1), **job["result"]
    )
    (args.output / "result.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report), flush=True)


if __name__ == "__main__":
    main()
