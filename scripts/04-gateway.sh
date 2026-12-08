#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
docker compose up -d --build gateway
for i in {1..30}; do curl -fsS http://127.0.0.1:18080/healthz && exit 0; sleep 2; done
exit 1
