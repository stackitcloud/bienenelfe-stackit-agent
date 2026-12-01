"""Shared, GPU-independent model selection and generation geometry."""

import math
import json


def artifacts_ready(root, spec):
    """Both base weights and optional adapters must match their pinned revision."""
    specs = (
        [spec]
        + spec.get("dependencies", [])
        + ([spec["distillation"]] if spec.get("distillation") else [])
    )
    for item in specs:
        directory = root / item["directory"]
        try:
            manifest = json.loads((directory / "download-manifest.json").read_text())
            if manifest != {key: item[key] for key in ("model", "revision")}:
                return False
        except (OSError, ValueError):
            return False
        if any(
            not (directory / item[key]).is_file()
            for key in ("high_noise", "low_noise")
            if key in item
        ):
            return False
    return True


def model_kind(kind, has_images, config):
    if kind == "video" and has_images:
        return "video_image"
    if kind == "image" and has_images and "image_edit" in config:
        return "image_edit"
    return kind


def dimensions(spec, aspect, reference_size=None):
    if aspect != "source":
        return tuple(spec["sizes"][aspect])
    if not reference_size:
        return tuple(spec["sizes"]["landscape"])
    # Bound total pixels as well as each edge, including extreme panoramas.
    ratio = reference_size[0] / reference_size[1]
    area = spec["sizes"]["landscape"][0] * spec["sizes"]["landscape"][1]
    candidates = [
        (w, h) for w in range(256, 1537, 32) for h in range(256, 1537, 32) if w * h <= area
    ]
    # Prefer the source ratio while retaining resolution. Extreme panoramas
    # reach the edge limits; the worker letterboxes instead of distorting them.
    best_ratio = min(abs(math.log(w / h / ratio)) for w, h in candidates)
    close = [(w, h) for w, h in candidates if abs(math.log(w / h / ratio)) <= best_ratio + 0.015]
    return max(close, key=lambda size: size[0] * size[1])


def video_frames(seconds, fps):
    """Generate on Wan's 4k+1 grid, then trim only surplus final frames."""
    target = seconds * fps
    return 4 * math.ceil((target - 1) / 4) + 1, target
