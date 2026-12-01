"""Download pinned public model artifacts; install ACE implementation files from the pinned source."""

from pathlib import Path
import json, yaml, os

os.environ.setdefault("HF_XET_RECONSTRUCT_WRITE_SEQUENTIALLY", "1")
from huggingface_hub import snapshot_download

models = yaml.safe_load(Path(os.environ.get("MEDIA_CONFIG", "/app/models.yaml")).read_text())
seen = set()
downloads = []
for kind in ("image", "video", "analysis", "video_image", "image_edit", "speech", "music"):
    if kind not in models:
        continue
    spec = models[kind]
    downloads.append((kind, spec, spec.get("download_patterns")))
    for dependency in spec.get("dependencies", []):
        downloads.append((kind + "_dependency", dependency, dependency.get("download_patterns")))
    if spec.get("distillation"):
        adapter = spec["distillation"]
        downloads.append(
            (
                kind + "_distillation",
                adapter,
                [adapter["high_noise"], adapter["low_noise"], "README.md", "LICENSE*"],
            )
        )
for kind, spec, patterns in downloads:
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
        allow_patterns=patterns
        or [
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
    if spec.get("source_variant"):
        import shutil

        for source in (Path("/opt/ace/acestep/models") / spec["source_variant"]).glob("*.py"):
            shutil.copyfile(source, target / source.name)
    (target / "download-manifest.json").write_text(
        json.dumps({"model": spec["model"], "revision": spec["revision"]})
    )
    print("Ready:", kind, flush=True)
