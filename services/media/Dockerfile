FROM pytorch/pytorch:2.8.0-cuda12.8-cudnn9-runtime@sha256:417bd75df6365104c283ea4c1651fb3530d9eb5a4c2fafa51943cff2a94e6385 AS audio-runtime
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg sox libsndfile1 && rm -rf /var/lib/apt/lists/*
RUN python -m venv /opt/audio
RUN /opt/audio/bin/pip install --no-cache-dir torch==2.10.0 torchvision==0.25.0 torchaudio==2.10.0 --index-url https://download.pytorch.org/whl/cu128
COPY services/media/requirements-audio.txt /tmp/requirements-audio.txt
RUN /opt/audio/bin/pip install --no-cache-dir -r /tmp/requirements-audio.txt
ADD https://codeload.github.com/ACE-Music/ACE-Step-1.5/tar.gz/ca1e85fe9430179831e6bc6be790c332190a3866 /tmp/ace.tar.gz
RUN echo 'b464c11f00af00e1e089a09f58a03962f803c080f116fd0517dbe5ec839706b3  /tmp/ace.tar.gz' | sha256sum --check && mkdir /opt/ace && tar -xzf /tmp/ace.tar.gz -C /opt/ace --strip-components=1 && rm /tmp/ace.tar.gz

FROM audio-runtime AS runtime
WORKDIR /app
COPY services/media/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY services/media/models*.yaml services/media/download.py services/media/worker.py services/media/app.py services/media/image_inputs.py services/media/model_config.py services/media/quantized_video.py services/media/pipeline.py services/media/audio_worker.py services/media/audio_mix.py services/media/video_sequence.py services/media/flux3.py services/media/image_handoff.py services/media/image_review.py services/media/gpu_health.py ./
ENV HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 TOKENIZERS_PARALLELISM=false PYTHONUNBUFFERED=1 PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True
COPY services/contracts/image_plan.py ./
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8093", "--no-access-log"]
