"""Compare deployed Wan settings with unaccelerated sampling inside the media image.

Operator-only GPU check. Mount an authorized reference and a private output directory.
Run while this GPU is reserved for evaluation; never alongside the live media worker.
"""

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

from PIL import Image, ImageOps
import yaml


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--config", default="/app/models.quality.yaml", type=Path)
    parser.add_argument("--seconds", type=int, choices=range(1, 11), default=3)
    parser.add_argument("--seed", type=int, default=20261201)
    parser.add_argument("--timeout", type=int, default=3300)
    parser.add_argument("--prompt-file", type=Path, help="Optional private motion prompt")
    args = parser.parse_args()
    os.umask(0o077)
    args.output.mkdir(parents=True, exist_ok=True)
    settings = yaml.safe_load(args.config.read_text())
    if settings["video_image"].get("pipeline") != "wan_i2v_moe":
        raise ValueError("This comparison requires the Wan A14B image-to-video profile")
    if settings["video_image"].get("steps") != 4 or not settings["video_image"].get("distillation"):
        raise ValueError("The baseline must be the deployed four-step distilled profile")
    reference = ImageOps.exif_transpose(Image.open(args.reference)).convert("RGB")
    reference_hash = hashlib.sha256(reference.tobytes()).hexdigest()
    reports = []
    for variant in ("fast", "standard"):
        directory = args.output / variant
        directory.mkdir(mode=0o700)
        reference.save(directory / "input-0.png")
        request = {
            "kind": "video",
            "input_count": 1,
            "seconds": args.seconds,
            "aspect": "source",
            "seed": args.seed,
            "preserve_appearance": True,
            "prompt": (
                "The people in the reference photograph remain in their exact places and poses. "
                "Very subtle natural breathing and small relaxed movements. Fixed camera, "
                "no zoom, no pose changes. Keep every person, face, hairstyle, outfit and "
                "the background consistent with the photograph."
            ),
        }
        if args.prompt_file:
            request["prompt"] = args.prompt_file.read_text().strip()
            if not request["prompt"]:
                raise ValueError("The custom motion prompt is empty")
        (directory / "request.json").write_text(json.dumps(request))
        config = copy.deepcopy(settings)
        if variant == "standard":
            config["video_image"].pop("distillation", None)
            config["video_image"].update(steps=40, guidance=3.5)
        config_path = directory / "config.yaml"
        config_path.write_text(yaml.safe_dump(config))
        start = time.monotonic()
        with (directory / "worker.log").open("w") as log:
            try:
                result = subprocess.run(
                    ["python", "/app/worker.py", str(directory)],
                    env={**os.environ, "MEDIA_CONFIG": str(config_path)},
                    stdout=log,
                    stderr=log,
                    timeout=args.timeout,
                )
                status = "completed" if result.returncode == 0 else "failed"
            except subprocess.TimeoutExpired:
                status = "timeout"
        report = {
            "variant": variant,
            "status": status,
            "elapsed_seconds": round(time.monotonic() - start, 1),
            "reference_sha256": reference_hash,
        }
        if (directory / "result.json").is_file():
            report["result"] = json.loads((directory / "result.json").read_text())
        (directory / "report.json").write_text(json.dumps(report, indent=2))
        reports.append(report)
        print(json.dumps(report), flush=True)
    (args.output / "report.json").write_text(json.dumps(reports, indent=2))
    if any(item["status"] != "completed" for item in reports):
        raise SystemExit("At least one comparison failed; inspect the private worker logs")


if __name__ == "__main__":
    main()
