#!/usr/bin/env bash
# Dedicated Ubuntu 24.04 media host; cloud-init resumes after the driver reboot.
set -euo pipefail
[[ $EUID == 0 ]] || { echo 'Run as root.' >&2; exit 1; }
mkdir -p /opt/kolibri /var/lib/kolibri
exec > >(tee -a /var/log/kolibri-media-install.log) 2>&1
export DEBIAN_FRONTEND=noninteractive
if [[ ${1:-} != --runtime ]]; then
  cat > /etc/systemd/system/kolibri-media-bootstrap.service <<'UNIT'
[Unit]
Description=Prepare dedicated media inference host
Wants=network-online.target
After=network-online.target cloud-final.service
ConditionPathExists=!/var/lib/kolibri/media-host-ready
[Service]
Type=oneshot
ExecStart=/bin/bash /opt/kolibri/install-media-host.sh --runtime
TimeoutStartSec=infinity
[Install]
WantedBy=multi-user.target
UNIT
  systemctl daemon-reload
  systemctl enable kolibri-media-bootstrap.service
  apt-get update
  apt-get install -y ca-certificates curl gnupg docker.io docker-compose-v2 "linux-headers-$(uname -r)" nvidia-driver-570-server
  systemctl enable --now docker
  if ! nvidia-smi; then
    shutdown -r +1
    exit 0
  fi
fi
nvidia-smi
[[ $(nvidia-smi --query-gpu=name --format=csv,noheader | wc -l) == 1 ]]
curl -fsSL --retry 3 https://nvidia.github.io/libnvidia-container/gpgkey | gpg --dearmor --yes -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
curl -fsSL --retry 3 https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' > /etc/apt/sources.list.d/nvidia-container-toolkit.list
apt-get update
apt-get install -y nvidia-container-toolkit
nvidia-ctk runtime configure --runtime=docker
systemctl restart docker
systemctl enable --now nvidia-cdi-refresh.path
systemctl restart nvidia-cdi-refresh.service
touch /var/lib/kolibri/media-host-ready
echo 'Media host ready. Deploy the media Compose service next.'
