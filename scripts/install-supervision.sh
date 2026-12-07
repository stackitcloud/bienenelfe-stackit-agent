#!/usr/bin/env bash
# Run on the selected host after its Compose deployment has been configured.
set -euo pipefail
[[ $EUID == 0 ]] || { echo 'Run as root.' >&2; exit 1; }
role=${1:?Specify application or media}
case "$role" in
  application) unit=kolibri ;;
  media) unit=kolibri-media ;;
  *) exit 2 ;;
esac
[[ -f /opt/kolibri/scripts/supervise.py ]]
systemctl enable docker containerd nvidia-cdi-refresh.path
cat > "/etc/systemd/system/$unit.service" <<UNIT
[Unit]
Description=Bienenelfe $role deployment
Wants=network-online.target nvidia-cdi-refresh.service
Requires=docker.service
After=network-online.target docker.service nvidia-cdi-refresh.service
PartOf=docker.service
StartLimitIntervalSec=0
[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory=/opt/kolibri
ExecStart=/usr/bin/python3 /opt/kolibri/scripts/supervise.py $role start
ExecStop=/usr/bin/python3 /opt/kolibri/scripts/supervise.py $role stop
Restart=on-failure
RestartSec=30
TimeoutStartSec=720
TimeoutStopSec=150
[Install]
WantedBy=multi-user.target
UNIT
# Replace the override previously installed by install-features.sh.
if [[ "$role" == application && -f /etc/systemd/system/kolibri.service.d/features.conf ]]; then
  cat > /etc/systemd/system/kolibri.service.d/features.conf <<'UNIT'
[Service]
ExecStart=
ExecStart=/usr/bin/python3 /opt/kolibri/scripts/supervise.py application start
TimeoutStartSec=720
UNIT
fi
cat > /etc/systemd/system/kolibri-recovery.service <<UNIT
[Unit]
Description=Recover unhealthy Bienenelfe services
After=docker.service $unit.service
[Service]
Type=oneshot
ExecStart=/usr/bin/python3 /opt/kolibri/scripts/supervise.py $role check
TimeoutStartSec=600
UNIT
cat > /etc/systemd/system/kolibri-recovery.timer <<'UNIT'
[Unit]
Description=Check Bienenelfe service health every minute
[Timer]
OnBootSec=2min
OnUnitInactiveSec=1min
AccuracySec=5s
[Install]
WantedBy=timers.target
UNIT
# Friendly operator aliases preserve the original enabled unit and Compose identity.
if [[ "$role" == application ]]; then alias_unit=bienenelfe; else alias_unit=bienenelfe-media; fi
ln -sfn "$unit.service" "/etc/systemd/system/$alias_unit.service"
ln -sfn kolibri-recovery.service /etc/systemd/system/bienenelfe-recovery.service
ln -sfn kolibri-recovery.timer /etc/systemd/system/bienenelfe-recovery.timer
ln -sfn /opt/kolibri /opt/bienenelfe
ln -sfn /var/lib/kolibri /var/lib/bienenelfe
systemctl daemon-reload
systemctl enable --now "$unit.service" kolibri-recovery.timer
