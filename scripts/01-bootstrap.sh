#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
mkdir -p secrets backups
python3 - <<'PY'
import json,secrets,os
from pathlib import Path
p=Path('secrets/keys.json')
if not p.exists():
 with p.open('x') as f: json.dump({x:secrets.token_urlsafe(48) for x in ['kora-finance','guinea-tender-ia','qualification']},f)
os.chmod(p,0o600)
PY
