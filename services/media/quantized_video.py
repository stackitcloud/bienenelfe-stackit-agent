"""Revision-keyed NF4 caches for the two Wan I2V experts on one GPU."""

import hashlib
import importlib.metadata
import json
import shutil
import uuid
from pathlib import Path


def chunk_feed_forward(model, chunk_size=4096):
    """Bound token-wise MLP activations without changing temporal attention.

    Wan's MLP acts independently at each token. Keep attention over the entire
    clip, but avoid materializing its wide MLP intermediates for every frame at
    once. Install after LoRAs; caches contain only the original base weights.
    """
    import torch

    for block in model.blocks:
        original = block.ffn.forward

        def forward(hidden_states, _original=original):
            if hidden_states.shape[1] <= chunk_size:
                return _original(hidden_states)
            output = torch.empty_like(hidden_states)
            for start in range(0, hidden_states.shape[1], chunk_size):
                end = start + chunk_size
                output[:, start:end] = _original(hidden_states[:, start:end])
            return output

        block.ffn.forward = forward


def load_experts(modelpath, spec, progress):
    import torch
    from diffusers import BitsAndBytesConfig, WanTransformer3DModel

    if spec.get("quantization") != "nf4":
        raise ValueError("Wan I2V 14B requires the NF4 adapter on this host")
    experts = {}
    for component in ("transformer", "transformer_2"):
        identity = {
            "model": spec["model"],
            "revision": spec["revision"],
            "component": component,
            "quantization": "nf4-double-bf16",
            **{
                name: importlib.metadata.version(name)
                for name in ("torch", "diffusers", "bitsandbytes")
            },
        }
        key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
        cache = Path("/cache") / key
        ready = cache / "quantization-manifest.json"
        kwargs = dict(
            torch_dtype=torch.bfloat16,
            local_files_only=True,
            use_safetensors=True,
            device_map={"": 0},
        )
        if ready.is_file() and json.loads(ready.read_text()) == identity:
            expert = WanTransformer3DModel.from_pretrained(cache, **kwargs)
        else:
            progress("preparing_model")
            expert = WanTransformer3DModel.from_pretrained(
                modelpath,
                subfolder=component,
                quantization_config=BitsAndBytesConfig(
                    load_in_4bit=True,
                    bnb_4bit_quant_type="nf4",
                    bnb_4bit_use_double_quant=True,
                    bnb_4bit_compute_dtype=torch.bfloat16,
                ),
                **kwargs,
            )
            cache.parent.mkdir(parents=True, exist_ok=True)
            staging = cache.parent / ("staging-" + uuid.uuid4().hex)
            try:
                expert.save_pretrained(staging, safe_serialization=True)
                (staging / "quantization-manifest.json").write_text(json.dumps(identity))
                if cache.exists():
                    shutil.rmtree(cache)
                staging.rename(cache)
            finally:
                if staging.exists():
                    shutil.rmtree(staging)
        experts[component] = expert
    return experts
