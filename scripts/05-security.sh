#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
code=$(curl -sS -o /dev/null -w '%{http_code}' -H 'Content-Type: application/json' -d '{"prompt":"test"}' http://127.0.0.1:18080/v1/chat)
[[ "$code" == 401 ]]
[[ -z "$(docker compose port ollama 11434 2>/dev/null || true)" ]]
echo 'PASS: absence de cle refusee; Ollama non publie'
