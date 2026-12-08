#!/usr/bin/env bash
# Construit et demarre la passerelle, puis exige une readiness REELLE
# (Ollama joignable + modele installe + cles valides), pas seulement /healthz.
. "$(dirname "$0")/lib.sh"
compose up -d --build gateway
for i in $(seq 1 45); do
  if out=$(curl -fsS "http://127.0.0.1:${GATEWAY_PORT}/readyz" 2>/dev/null); then
    log "READY $out"; exit 0
  fi
  sleep 2
done
curl -sS "http://127.0.0.1:${GATEWAY_PORT}/readyz" || true
die "la passerelle n'est pas prete"
