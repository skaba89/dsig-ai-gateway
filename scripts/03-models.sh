#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
docker compose exec -T ollama ollama pull qwen3:1.7b
docker compose exec -T ollama ollama list
