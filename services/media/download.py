"""Download only pinned, public safetensors pipelines; no custom model code."""

from pathlib import Path
import json, yaml, os

os.environ.setdefault("HF_XET_RECONSTRUCT_WRITE_SEQUENTIALLY", "1")
from huggingface_hub import snapshot_download

models = yaml.safe_load(Path(os.environ.get("MEDIA_CONFIG", "/app/models.yaml")).read_text())
seen = set()
for kind in ("image", "video", "analysis", "video_image", "image_edit"):
    if kind not in models:
        continue
    spec = models[kind]
    identity = (spec["model"], spec["revision"], spec["directory"])
    if identity in seen:
        continue
    seen.add(identity)
    target = Path("/models") / spec["directory"]
    print("Downloading", spec["model"], spec["revision"], flush=True)
    snapshot_download(
        spec["model"],
        revision=spec["revision"],
        local_dir=target,
        allow_patterns=[
            "*.json",
            "*.safetensors",
            "*.txt",
            "*.model",
            "*.jinja",
            "model_index.json",
            "scheduler/*",
            "tokenizer/*",
            "text_encoder/*.json",
            "text_encoder/*.safetensors",
            "transformer/*.json",
            "transformer/*.safetensors",
            "vae/*.json",
            "vae/*.safetensors",
            "README.md",
            "LICENSE*",
        ],
        max_workers=1,
    )
    (target / "download-manifest.json").write_text(
        json.dumps({"model": spec["model"], "revision": spec["revision"]})
    )
    print("Ready:", kind, flush=True)
