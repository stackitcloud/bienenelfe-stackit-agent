#!/usr/bin/env bash
set -euo pipefail
umask 077
source "$(dirname -- "$0")/env.sh"
cd "$KOLIBRI_ROOT"
mkdir -p .local
kolibri_auth
project=${STACKIT_PROJECT_ID:?Set STACKIT_PROJECT_ID or configure .local/deployment.json}
region=eu01
stackit server machine-type list -p "$project" --region "$region" -o json > .local/machine-types.json
stackit quota list -p "$project" --region "$region" -o json > .local/quotas.json
stackit image list --all -p "$project" --region "$region" -o json > .local/images.json
python3 - <<'PY'
import os,pathlib,urllib.request
request=urllib.request.Request('https://iaas.api.stackit.cloud/v2/regions/eu01/availability-zones',
    headers={'Authorization':'Bearer '+os.environ['STACKIT_ACCESS_TOKEN']})
with urllib.request.urlopen(request,timeout=30) as response:
    pathlib.Path('.local/availability-zones.json').write_bytes(response.read())
PY
if [[ ! -f .local/id_ed25519 ]]; then
  ssh-keygen -q -t ed25519 -N '' -C kolibri-test -f .local/id_ed25519
fi
curl -4fsS --retry 3 --max-time 20 https://api.ipify.org > .local/operator-ip
python3 - <<'PY'
import ipaddress,json,pathlib,os
p=pathlib.Path('.local')
types=json.loads((p/'machine-types.json').read_text())
assert any(x['name']=='n2.28d.g2' for x in types.get('items',[])), 'Requested machine type not offered'
quotas=json.loads((p/'quotas.json').read_text())
for resource,required in {'vcpu':28,'ram':102400,'gigabytes':256,'volumes':1,'publicIps':1,'networks':1,'nics':1,'securityGroups':1,'securityGroupRules':3}.items():
    q=quotas.get(resource)
    if q and q.get('limit',-1)>=0:
        assert q['limit']-q.get('usage',0)>=required, f'Insufficient {resource} quota: {q}'
images=json.loads((p/'images.json').read_text())
images=images.get('items',[]) if isinstance(images,dict) else images
images=[x for x in images if x['name']=='Ubuntu 24.04' and x['status']=='AVAILABLE' and x.get('config',{}).get('architecture')=='x86']
assert len(images)==1, 'Unable to select Ubuntu 24.04 x86 image'
ip=str(ipaddress.IPv4Address((p/'operator-ip').read_text().strip()))
azs=json.loads((p/'availability-zones.json').read_text())
print('Availability zones:',json.dumps(azs))
print('Machine type: n2.28d.g2; quota snapshot: .local/quotas.json')
print('Catalog and quotas do NOT prove free GPU capacity; an allocation attempt is required.')
config_path=pathlib.Path('infra/compute/environment.auto.tfvars.json')
config=json.loads(config_path.read_text()) if config_path.exists() else {}
config.update({'project_id':os.environ['STACKIT_PROJECT_ID'],'image_id':images[0]['id'],'ssh_allowed_cidr':ip+'/32'})
config_path.write_text(json.dumps(config,indent=2)+'\n')
PY
