#!/usr/bin/env bash
# Run as root in /opt/kolibri after initial GPU/model provisioning.
set -euo pipefail
[[ $EUID == 0 ]] || { echo 'Run as root.' >&2; exit 1; }
cd /opt/kolibri
umask 077
mkdir -p .secrets
python3 - <<'PY'
import pathlib,secrets,json,os
e=pathlib.Path('.env')
lines=e.read_text().splitlines() if e.exists() else []
if not any(x.startswith('WEB_DOMAIN=') for x in lines):
 domain=os.environ.get('WEB_DOMAIN','').strip()
 if not domain:raise SystemExit('Configure WEB_DOMAIN in /opt/kolibri/.env before installation.')
 lines.append('WEB_DOMAIN='+domain)
domain=next(x.split('=',1)[1] for x in lines if x.startswith('WEB_DOMAIN='))
if not any(x.startswith('LLAMA_COMMIT=') for x in lines):lines.append('LLAMA_COMMIT='+pathlib.Path('llama.commit').read_text().strip())
e.write_text('\n'.join(lines)+'\n')
p=pathlib.Path('.secrets/admin.json')
if p.exists():a=json.loads(p.read_text())
else:
 a={'email':'admin@kolibri.local','password':secrets.token_urlsafe(24),'url':'https://'+domain,'service_token':secrets.token_urlsafe(40)};p.write_text(json.dumps(a));p.chmod(0o600)
p=pathlib.Path('.secrets/knowledge.env')
if not p.exists():p.write_text('SERVICE_TOKEN='+a['service_token']+'\n')
p=pathlib.Path('.secrets/webui.env')
if not p.exists():p.write_text('OPENAI_API_KEY='+a['service_token']+'\nWEBUI_SECRET_KEY='+secrets.token_urlsafe(48)+'\nWEBUI_ADMIN_EMAIL='+a['email']+'\nWEBUI_ADMIN_PASSWORD='+a['password']+'\nWEBUI_ADMIN_NAME=Bienenelfe Administrator\n')
# The extraction endpoint uses the same internal service credential, never a public key.
p=pathlib.Path('.secrets/webui.env')
lines=[line for line in p.read_text().splitlines() if not line.startswith('EXTERNAL_DOCUMENT_LOADER_API_KEY=')]
lines.append('EXTERNAL_DOCUMENT_LOADER_API_KEY='+a['service_token'])
p.write_text('\n'.join(lines)+'\n')
PY
python3 deploy/search/configure.py
# Create the media environment before Compose resolves env_file declarations.
python3 - <<'PYMEDIA'
from pathlib import Path
import secrets
p=Path('.secrets/media.env')
if not p.exists():
 values=dict(line.split('=',1) for line in Path('.secrets/knowledge.env').read_text().splitlines() if '=' in line)
 p.write_text('SERVICE_TOKEN='+values['SERVICE_TOKEN']+'\nMEDIA_SIGNING_KEY='+secrets.token_urlsafe(48)+'\n');p.chmod(0o600)
PYMEDIA
docker compose config --quiet
# Dedicated media deployments keep the old local worker at zero replicas.
if ! grep -qx 'MEDIA_LOCAL_REPLICAS=0' .env; then
  bash scripts/configure-media.sh
fi
docker compose pull search webui
docker compose build knowledge validator documents
# On a new VM, replace the initial docker-run systemd unit before starting Compose.
if ! grep -q 'docker compose' /etc/systemd/system/kolibri.service; then
  cp /etc/systemd/system/kolibri.service .secrets/kolibri.service.before-features
  systemctl stop kolibri.service
fi
cat > /etc/systemd/system/kolibri.service <<'UNIT'
[Unit]
Description=Bienenelfe, Open WebUI and STACKIT knowledge
Requires=docker.service
After=docker.service network-online.target
PartOf=docker.service
[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory=/opt/kolibri
ExecStart=/usr/bin/docker compose up -d --wait --wait-timeout 360
ExecStop=/usr/bin/docker compose stop -t 30
TimeoutStartSec=420
TimeoutStopSec=60
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable kolibri.service
docker compose up -d --wait --wait-timeout 360 kolibri validator knowledge semantic search documents webui
python3 scripts/bootstrap-webui.py
touch .secrets/webui-bootstrap.done
docker compose up -d --force-recreate gateway
docker compose exec -T gateway caddy validate --config /etc/caddy/Caddyfile >/dev/null
docker compose exec -T gateway caddy reload --config /etc/caddy/Caddyfile >/dev/null
# Allow the full stack enough time after a host reboot.
mkdir -p /etc/systemd/system/kolibri.service.d
cat > /etc/systemd/system/kolibri.service.d/features.conf <<'UNIT'
[Service]
ExecStart=
ExecStart=/usr/bin/docker compose up -d --wait --wait-timeout 360
TimeoutStartSec=420
UNIT
systemctl daemon-reload
docker compose ps
bash scripts/install-supervision.sh application
printf 'Open WebUI is ready. Admin credentials: /opt/kolibri/.secrets/admin.json (root only).\n'
