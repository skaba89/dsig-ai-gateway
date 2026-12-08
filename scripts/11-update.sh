#!/usr/bin/env bash
# Mise a jour de la passerelle avec retour arriere automatique.
# 1) sauvegarde 2) marque l'image courante comme rollback 3) reconstruit
# 4) exige /readyz + controles securite, sinon restaure l'image precedente.
. "$(dirname "$0")/lib.sh"
bash scripts/00-preflight.sh
bash scripts/10-backup.sh
ts=$(date -u +%Y%m%dT%H%M%SZ)
if docker image inspect "dsig-ai-gateway:${GATEWAY_TAG:-local}" >/dev/null 2>&1; then
  docker tag "dsig-ai-gateway:${GATEWAY_TAG:-local}" "dsig-ai-gateway:rollback-$ts"
  echo "dsig-ai-gateway:rollback-$ts" > state/last-rollback-image
  log "image precedente marquee dsig-ai-gateway:rollback-$ts"
fi
if bash scripts/04-gateway.sh && bash scripts/05-security.sh; then
  log "MISE A JOUR OK"
else
  log "ECHEC : retour arriere"
  bash scripts/12-rollback.sh
  exit 1
fi
