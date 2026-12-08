#!/usr/bin/env bash
. "$(dirname "$0")/lib.sh"
bash scripts/00-preflight.sh
bash scripts/01-bootstrap.sh
compose config -q
compose pull ollama
compose up -d ollama
for i in $(seq 1 30); do
  compose exec -T ollama ollama list >/dev/null 2>&1 && break
  (( i == 30 )) && die "Ollama ne repond pas"
  sleep 2
done
# Consigne les digests reellement utilises (figeage des images qualifiees).
compose images --format json > state/images.lock
log "Ollama pret ; digests consignes dans state/images.lock"
