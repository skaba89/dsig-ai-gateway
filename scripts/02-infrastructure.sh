#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
bash scripts/00-preflight.sh
bash scripts/01-bootstrap.sh
docker compose config -q
docker compose up -d ollama
