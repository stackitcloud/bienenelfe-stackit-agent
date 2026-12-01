#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "$0")/.." && pwd)
mkdir -p "$root/.tools"
KOLIBRI_TOOL_DIR="$root/.tools" python3 - <<'PY'
import hashlib,io,json,os,pathlib,platform,urllib.request,zipfile
assert platform.system()=='Linux' and platform.machine()=='x86_64', 'Linux amd64 required'
version='1.13.10'
base=f'https://github.com/opentofu/opentofu/releases/download/v{version}/'
name=f'tofu_{version}_linux_amd64.zip'
data=urllib.request.urlopen(base+name,timeout=90).read()
sums=urllib.request.urlopen(base+f'tofu_{version}_SHA256SUMS',timeout=30).read().decode()
assert any(line.split()[0]==hashlib.sha256(data).hexdigest() and line.split()[-1].lstrip('*')==name for line in sums.splitlines()), 'Checksum mismatch'
p=pathlib.Path(os.environ['KOLIBRI_TOOL_DIR'])/'tofu'
p.write_bytes(zipfile.ZipFile(io.BytesIO(data)).read('tofu'));p.chmod(0o755)
print('Installed OpenTofu',version,'with verified release checksum:',p)
PY
