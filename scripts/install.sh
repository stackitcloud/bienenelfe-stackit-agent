#!/usr/bin/env bash
# Ubuntu 24.04, 2x NVIDIA L40S. Invoked by cloud-init; resumes after reboot.
set -euo pipefail
umask 022
[[ $EUID == 0 ]] || { echo 'Run as root.' >&2; exit 1; }
mkdir -p /opt/kolibri /var/lib/kolibri
exec > >(tee -a /var/log/kolibri-install.log) 2>&1
trap 'echo "Installation failed at line $LINENO; inspect /var/log/kolibri-install.log"' ERR
export DEBIAN_FRONTEND=noninteractive

if [[ ${1:-} != --runtime ]]; then
  cat > /etc/systemd/system/kolibri-bootstrap.service <<'UNIT'
[Unit]
Description=Build and install Bienenelfe after NVIDIA driver reboot
Wants=network-online.target
After=network-online.target cloud-final.service
ConditionPathExists=!/var/lib/kolibri/installed
[Service]
Type=oneshot
ExecStart=/bin/bash /opt/kolibri/install.sh --runtime
TimeoutStartSec=infinity
[Install]
WantedBy=multi-user.target
UNIT
  systemctl daemon-reload
  systemctl enable kolibri-bootstrap.service
  apt-get update
  apt-get install -y ca-certificates curl gnupg docker.io "linux-headers-$(uname -r)" nvidia-driver-570-server
  systemctl enable --now docker
  if ! nvidia-smi; then
    echo 'Driver installed; rebooting to load it. Bootstrap continues automatically.'
    shutdown -r +1
    exit 0
  fi
fi

nvidia-smi
gpu_count=$(nvidia-smi --query-gpu=name --format=csv,noheader | wc -l)
[[ $gpu_count == 2 ]] || { echo "Expected 2 GPUs, found $gpu_count" >&2; exit 1; }
apt-get update
apt-get install -y ca-certificates curl gnupg docker.io
curl -fsSL --retry 3 https://nvidia.github.io/libnvidia-container/gpgkey | gpg --dearmor --yes -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
curl -fsSL --retry 3 https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list | \
  sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' > /etc/apt/sources.list.d/nvidia-container-toolkit.list
apt-get update
apt-get install -y nvidia-container-toolkit
nvidia-ctk runtime configure --runtime=docker
systemctl restart docker
systemctl enable --now nvidia-cdi-refresh.path
systemctl restart nvidia-cdi-refresh.service

llama_commit=$(tr -d '\n' < /opt/kolibri/llama.commit)
[[ $llama_commit =~ ^[0-9a-f]{40}$ ]] || { echo 'Invalid llama.cpp commit' >&2; exit 1; }
cat > /opt/kolibri/Dockerfile <<'DOCKER'
FROM nvidia/cuda:12.8.1-devel-ubuntu24.04
ARG LLAMA_COMMIT
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential cmake ninja-build git ca-certificates libcurl4-openssl-dev libssl-dev python3 python3-venv \
    && rm -rf /var/lib/apt/lists/*
RUN git init /src && cd /src && git remote add origin https://github.com/ggml-org/llama.cpp.git \
    && git fetch --depth 1 origin "$LLAMA_COMMIT" && git checkout --detach FETCH_HEAD
RUN cmake -S /src -B /src/build -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=89 -DGGML_NATIVE=OFF -DBUILD_SHARED_LIBS=OFF \
    && cmake --build /src/build --target llama-server -j 8
RUN python3 -m venv /venv && /venv/bin/pip install --no-cache-dir 'huggingface_hub==1.1.5'
ENTRYPOINT ["/src/build/bin/llama-server"]
DOCKER
docker build --build-arg "LLAMA_COMMIT=$llama_commit" -t "kolibri-llama:$llama_commit" /opt/kolibri

# Pinned official Q4_K_M (~4-bit weights). Download before serving; cached across restarts.
docker run --rm --entrypoint /venv/bin/python -v /var/lib/kolibri:/models "kolibri-llama:$llama_commit" -c \
  'from huggingface_hub import hf_hub_download; hf_hub_download(repo_id="Aleph-Alpha/Bienenelfe-1.1-GGUF", filename="Kolibri-1.1-Q4_K_M.gguf", revision="90116812a1669494a894b729e677ed75d6068320", local_dir="/models")'
cat > /etc/systemd/system/kolibri.service <<UNIT
[Unit]
Description=Bienenelfe 1.1 GGUF on two L40S GPUs
Requires=docker.service
After=docker.service network-online.target
[Service]
Restart=on-failure
RestartSec=15
ExecStartPre=-/usr/bin/docker rm -f kolibri
ExecStart=/usr/bin/docker run --rm --name kolibri --device nvidia.com/gpu=all -e NVIDIA_VISIBLE_DEVICES=void --init --shm-size=8g -p 127.0.0.1:8000:8000 -v /var/lib/kolibri:/models:ro kolibri-llama:$llama_commit --model /models/Kolibri-1.1-Q4_K_M.gguf --alias bienenelfe-1.1,kolibri-1.1 --host 0.0.0.0 --port 8000 --n-gpu-layers 999 --split-mode layer --tensor-split 1,1 --ctx-size 65536 --parallel 1 --temp 1.0 --top-p 0.99 --top-k 128
ExecStop=/usr/bin/docker stop -t 30 kolibri
TimeoutStartSec=0
TimeoutStopSec=45
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now kolibri.service
for ((attempt=0; attempt<120; attempt++)); do
  if curl -fsS http://127.0.0.1:8000/health; then
    touch /var/lib/kolibri/installed
    echo 'Bienenelfe ready at 127.0.0.1:8000; use an SSH tunnel.'
    exit 0
  fi
  sleep 10
done
echo 'Health check timed out; inspect journalctl -u kolibri.' >&2
exit 1
