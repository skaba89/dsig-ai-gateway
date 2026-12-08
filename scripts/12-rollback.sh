#!/usr/bin/env bash
# Remet en service l'image de passerelle marquee par 11-update.sh.
# Ne touche ni aux volumes, ni a Ollama, ni aux autres applications.
. "$(dirname "$0")/lib.sh"
[[ -f state/last-rollback-image ]] || die "aucune image de rollback consignee"
img=$(cat state/last-rollback-image)
docker image inspect "$img" >/dev/null || die "image $img introuvable"
docker tag "$img" "dsig-ai-gateway:${GATEWAY_TAG:-local}"
compose up -d --no-build gateway
for _ in $(seq 1 30); do
  curl -fsS "http://127.0.0.1:${GATEWAY_PORT}/readyz" >/dev/null 2>&1 && { log "ROLLBACK OK ($img)"; exit 0; }
  sleep 2
done
die "rollback effectue mais readiness KO : intervention manuelle"
