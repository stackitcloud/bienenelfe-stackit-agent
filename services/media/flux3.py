"""Offline FLUX 3 generation with sequential prompt and image models on one GPU."""

import gc
import json
from pathlib import Path


def generate_image(modelpath, spec, job, images, progress):
    import torch
    from diffusers import ModularPipeline
    from model_config import dimensions

    dependency = next(item for item in spec["dependencies"] if item["role"] == "prompt_upsampler")
    prompt_path = Path("/models") / dependency["directory"]
    manifest = json.loads((prompt_path / "download-manifest.json").read_text())
    if manifest != {key: dependency[key] for key in ("model", "revision")}:
        raise ValueError("Prompt model manifest does not match the configured revision")

    blocks = ModularPipeline.from_pretrained(str(modelpath), local_files_only=True).blocks
    prompt_blocks = blocks.sub_blocks.pop("prompt_upsampler")
    prompt_pipe = prompt_blocks.init_pipeline(str(modelpath))
    prompt_pipe.load_components(
        pretrained_model_name_or_path=str(prompt_path),
        subfolder="",
        dtype=torch.bfloat16,
        local_files_only=True,
    )
    prompt_pipe.to("cuda")
    progress("encoding_prompt")
    arguments = {"prompt": job["prompt"]}
    if images:
        arguments["image"] = images
    with torch.inference_mode():
        caption = prompt_pipe(**arguments, output="prompt")
    if not isinstance(caption, str) or not caption.strip():
        raise ValueError("Image description preparation returned no usable caption")
    del prompt_pipe
    gc.collect()
    torch.cuda.empty_cache()

    # Do not keep the 9B prompt model resident alongside the image pipeline.
    progress("loading")
    pipe = blocks.init_pipeline(str(modelpath))
    pipe.load_components(
        pretrained_model_name_or_path=str(modelpath),
        dtype={"vae": torch.float32, "default": torch.bfloat16},
        local_files_only=True,
    )
    pipe.to("cuda")
    width, height = dimensions(spec, job["aspect"], images[0].size if images else None)
    arguments = {
        "prompt": caption,
        "width": width,
        "height": height,
        "num_inference_steps": spec["steps"],
        "generator": torch.Generator(device="cpu").manual_seed(job["seed"]),
    }
    if images:
        arguments["image"] = images
    progress("generating", 0, spec["steps"])
    with torch.inference_mode():
        result = pipe(**arguments, output="images")[0]
    return result, {
        "width": result.width,
        "height": result.height,
        "mime": "image/png",
        "seed": job["seed"],
        "steps": spec["steps"],
        "prompt_upsampler": {key: dependency[key] for key in ("model", "revision")},
        "prepared_prompt": caption,
        "prompt_source": "request",
    }
