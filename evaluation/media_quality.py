#!/usr/bin/env python3
"""Run repeatable GPU quality probes against a private media API.

Run inside the media container, where SERVICE_TOKEN is already set. Results are
private operator artifacts; they contain prompts but never access tokens/URLs.
Inspect the generated media: successful requests are not a quality score.
"""

import argparse
import base64
import json
import os
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

CASES = [
    {
        "name": "typography",
        "kind": "image",
        "aspect": "landscape",
        "prompt": "A professionally designed conference poster on an off-white background, with a large dark blue headline reading exactly 'STACKIT CLOUD', a smaller subtitle reading exactly 'Build in Europe', and a simple geometric blue cloud illustration underneath. Clean Swiss graphic design, generous whitespace, crisp readable typography. No other words or logos.",
    },
    {
        "name": "materials",
        "kind": "image",
        "aspect": "landscape",
        "prompt": "Product photograph of a cobalt blue ceramic teapot beside a transparent glass cup filled with amber tea, on a pale oak table. Exactly one teapot and one cup. Soft window light from the left, realistic reflections and shadows, crisp ceramic glaze, no text.",
    },
    {
        "name": "composition",
        "kind": "image",
        "aspect": "landscape",
        "prompt": "A realistic editorial photograph of a red bicycle leaning against a yellow brick wall, a small green potted plant to its right, warm afternoon sunlight. The full bicycle and both circular wheels are visible. No people, no text.",
    },
    {
        "name": "motion",
        "kind": "video",
        "aspect": "landscape",
        "seconds": 3,
        "prompt": "A single red paper boat floats slowly from left to right on a calm pond. Gentle ripples spread around the boat and golden afternoon light reflects in the water. Fixed camera, continuous natural motion, realistic video, no cuts, no text.",
    },
]


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--base", default="http://127.0.0.1:8093")
    parser.add_argument(
        "--case", choices=[c["name"] for c in CASES] + ["analysis", "edit", "animation"]
    )
    parser.add_argument("--seconds", type=int, choices=range(1, 11), default=3)
    parser.add_argument(
        "--prompt-file",
        type=Path,
        help="Private custom animation prompt; requires --reference --case animation",
    )
    parser.add_argument("--timeout", type=int, default=3600)
    parser.add_argument(
        "--reference",
        type=Path,
        help="Run analysis, editing and animation of this PNG instead of text-only cases",
    )
    args = parser.parse_args()
    if args.prompt_file and (not args.reference or args.case != "animation"):
        parser.error("--prompt-file requires --reference --case animation")
    args.output.mkdir(parents=True, exist_ok=True)

    def request(path, payload=None):
        req = urllib.request.Request(
            args.base + path,
            data=json.dumps(payload).encode() if payload is not None else None,
            headers={
                "Authorization": "Bearer " + os.environ["SERVICE_TOKEN"],
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=30) as response:
            return json.load(response)

    cases = CASES
    reference = None
    if args.reference:
        reference = (
            "data:image/png;base64," + base64.b64encode(args.reference.read_bytes()).decode()
        )
        cases = [
            {
                "name": "analysis",
                "kind": "analysis",
                "prompt": "Describe the objects, their colors and their relative positions in this image. Distinguish visible details from guesses.",
            },
            {
                "name": "edit",
                "kind": "image",
                "aspect": "source",
                "prompt": "Change only the blue teapot to emerald green. Preserve its shape and position. Keep the glass cup, tea, table, background and lighting unchanged.",
            },
            {
                "name": "animation",
                "kind": "video",
                "aspect": "landscape",
                "seconds": 3,
                "prompt": "A slow, gentle camera push towards the teapot and glass cup. Preserve both objects and their colors. Subtle natural light, realistic smooth motion, no cuts, no new objects.",
            },
        ]
    for case in cases:
        if args.case and args.case != case["name"]:
            continue
        case = dict(case)
        if case["kind"] == "video":
            case["seconds"] = args.seconds
            if reference:
                case["aspect"] = "source"
            if args.prompt_file:
                case["prompt"] = args.prompt_file.read_text().strip()
        payload = {k: v for k, v in case.items() if k != "name"}
        payload["seed"] = 42
        if reference:
            payload["images"] = [reference]
        started = time.monotonic()
        job = request("/jobs", payload)
        last = None
        while job["status"] in ("queued", "running"):
            state = job.get("progress", {})
            current = (state.get("stage"), state.get("step"))
            if current != last:
                print(case["name"], job["status"], current, flush=True)
                last = current
            if time.monotonic() - started > args.timeout:
                request("/jobs/" + job["id"] + "/cancel", {})
                raise TimeoutError(
                    "Quality probe exceeded its configured deadline; cancellation requested"
                )
            time.sleep(5)
            job = request("/jobs/" + job["id"])
        result = {
            "case": case,
            "seed": 42,
            "elapsed_seconds": round(time.monotonic() - started, 1),
            **{k: job.get(k) for k in ("id", "status", "error", "result")},
        }
        (args.output / (case["name"] + ".json")).write_text(json.dumps(result, indent=2) + "\n")
        if job["status"] != "completed":
            raise RuntimeError(f"{case['name']}: {job['status']}: {job.get('error')}")
        if case["kind"] == "analysis":
            (args.output / "analysis.txt").write_text(job["answer"])
            print(case["name"], "completed", result["elapsed_seconds"], flush=True)
            continue
        parsed = urlsplit(job["file_url"])
        suffix = ".png" if case["kind"] == "image" else ".mp4"
        with urllib.request.urlopen(
            args.base + parsed.path + "?" + parsed.query, timeout=60
        ) as response:
            (args.output / (case["name"] + suffix)).write_bytes(response.read())
        print(case["name"], "completed", result["elapsed_seconds"], flush=True)


if __name__ == "__main__":
    main()
