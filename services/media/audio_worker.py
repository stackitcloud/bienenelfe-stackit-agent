"""One speech/music stage in the isolated audio runtime; models are local and pinned."""

import json
import os
import sys
import time
from pathlib import Path
import yaml

jobdir, kind = Path(sys.argv[1]), sys.argv[2]
job = json.loads((jobdir / "request.json").read_text())
config = yaml.safe_load(Path(os.environ.get("MEDIA_CONFIG", "/app/models.yaml")).read_text())
spec = config[kind]
modelpath = Path("/models") / spec["directory"]
for artifact in [spec, *spec.get("dependencies", [])]:
    manifest = json.loads(
        (Path("/models") / artifact["directory"] / "download-manifest.json").read_text()
    )
    assert manifest == {k: artifact[k] for k in ("model", "revision")}, (
        "Audio model revision mismatch"
    )


def progress(stage, step=0, total=0):
    p = jobdir / "progress.tmp"
    p.write_text(json.dumps(dict(stage=stage, step=step, total=total, updated=time.time())))
    p.replace(jobdir / "progress.json")


progress(kind + "_loading")
import torch
import soundfile as sf
import numpy as np

torch.set_num_threads(8)
torch.manual_seed(job["seed"])
torch.cuda.set_per_process_memory_fraction(
    min(0.9, config["gpu_budget_mib"] * 1024**2 / torch.cuda.get_device_properties(0).total_memory)
)
if kind == "speech":
    from qwen_tts import Qwen3TTSModel

    model = Qwen3TTSModel.from_pretrained(
        str(modelpath),
        device_map="cuda:0",
        dtype=torch.bfloat16,
        attn_implementation="sdpa",
        local_files_only=True,
    )
    progress("speech_generating")
    with torch.inference_mode():
        waves, sr = model.generate_custom_voice(
            text=job["speech_text"],
            language=job.get("speech_language", "Auto"),
            speaker=job.get("speech_voice") or spec["default_voice"],
            instruct=job.get("speech_style", ""),
            max_new_tokens=2048,
        )
    audio = np.asarray(waves[0])
else:
    sys.path.insert(0, "/opt/ace")
    from acestep.handler import AceStepHandler
    from acestep.inference import GenerationParams, GenerationConfig, generate_music

    handler = AceStepHandler()
    status, ok = handler.initialize_service(
        project_root="/models/ace",
        config_path=modelpath.name,
        device="cuda",
        use_flash_attention=False,
        compile_model=False,
        offload_to_cpu=False,
    )
    if not ok:
        raise RuntimeError(status)
    seconds = float((jobdir / "audio-duration.txt").read_text())
    params = GenerationParams(
        caption=job["music_prompt"],
        lyrics=job.get("music_lyrics") or "[Instrumental]",
        instrumental=not bool(job.get("music_lyrics")),
        duration=max(spec["min_generation_seconds"], seconds),
        inference_steps=spec["steps"],
        guidance_scale=spec["guidance"],
        seed=job["seed"],
        thinking=False,
        use_cot_metas=False,
        use_cot_caption=False,
        use_cot_language=False,
    )
    progress("music_generating")
    result = generate_music(
        handler,
        None,
        params,
        GenerationConfig(
            batch_size=1, use_random_seed=False, seeds=[job["seed"]], audio_format="wav"
        ),
        save_dir=str(jobdir / "music-output"),
    )
    if not result.success or not result.audios:
        raise RuntimeError(result.error or "Music generation failed")
    audio, sr = sf.read(result.audios[0]["path"])
if not audio.size or not np.isfinite(audio).all() or np.max(np.abs(audio)) < 1e-5:
    raise RuntimeError("Audio generation returned invalid or silent audio")
sf.write(jobdir / (kind + ".wav"), audio, sr, subtype="PCM_16")
(jobdir / (kind + ".json")).write_text(
    json.dumps(
        dict(
            model=spec["model"],
            revision=spec["revision"],
            sample_rate=sr,
            duration_seconds=len(audio) / sr,
            peak_gpu_allocated_mib=round(torch.cuda.max_memory_allocated() / 1024**2),
        )
    )
)
