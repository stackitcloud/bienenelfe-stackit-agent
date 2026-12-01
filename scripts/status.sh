#!/usr/bin/env bash
set -euo pipefail
umask 077
source "$(dirname -- "$0")/env.sh"
cd "$KOLIBRI_ROOT"
mkdir -p .local
kolibri_auth
python3 - <<'PY'
import json,os,pathlib,urllib.request
base='https://iaas.api.stackit.cloud/v2/projects/'+os.environ['STACKIT_PROJECT_ID']+'/regions/eu01/servers'
headers={'Authorization':'Bearer '+os.environ['STACKIT_ACCESS_TOKEN']}
def get(url):
    with urllib.request.urlopen(urllib.request.Request(url,headers=headers),timeout=30) as response:
        return json.load(response)
items=get(base).get('items',[])
servers=[get(base+'/'+s['id']) for s in items if s.get('name')=='kolibri-test' and s.get('labels',{}).get('application')=='kolibri']
pathlib.Path('.local/server-status.json').write_text(json.dumps(servers,indent=2)+'\n')
if not servers:
    print('No kolibri-test server exists in this project/region.')
for server in servers:
    print(json.dumps({k:server.get(k) for k in ['id','availabilityZone','machineType','status','powerStatus','errorMessage','bootVolume']},indent=2))
PY
