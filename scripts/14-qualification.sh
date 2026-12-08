#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
bash scripts/05-security.sh
python3 - <<'PY'
import json,urllib.request,time
key=json.load(open('secrets/keys.json'))['qualification']
req=urllib.request.Request('http://127.0.0.1:18080/v1/chat',data=json.dumps({'prompt':'Reponds en francais: combien font deux plus deux ?','max_tokens':32}).encode(),headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'})
t=time.monotonic()
with urllib.request.urlopen(req,timeout=200) as r: result=json.load(r)
assert result['text'].strip()
print(json.dumps({'smoke':'PASS','seconds':round(time.monotonic()-t,2),'result':result},ensure_ascii=False))
PY
docker compose ps; docker stats --no-stream
