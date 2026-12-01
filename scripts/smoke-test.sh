#!/usr/bin/env bash
set -euo pipefail
# Run locally after establishing the SSH tunnel, or on the VM itself.
base=${KOLIBRI_URL:-http://127.0.0.1:8000}
curl -fsS --max-time 10 "$base/health"
curl -fsS --max-time 10 "$base/v1/models"
curl -fsS --max-time 180 "$base/v1/chat/completions" \
  -H 'Content-Type: application/json' \
  -d '{"model":"kolibri-1.1","messages":[{"role":"user","content":"Antworte ausschließlich mit dem Wort: bereit"}],"max_tokens":128,"temperature":0,"chat_template_kwargs":{"enable_thinking":false}}' \
  | python3 -c 'import sys,json; r=json.load(sys.stdin); assert r.get("choices"),r; s=r["choices"][0]["message"].get("content",""); assert "bereit" in s.lower(),r; print(s)'
