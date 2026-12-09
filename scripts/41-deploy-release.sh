#!/usr/bin/env bash
# Déploiement d'une version publiée (V19) : REC ou PRD, sur décision de l'exploitant.
#   CONFIRM_DEPLOY=yes bash scripts/41-deploy-release.sh release-0.5.0.json rec|prd
# 1) porte release_gate.py (empreintes, Trivy, SBOM, signature/qualification en PRD, budget)
# 2) sauvegarde 3) mémorise la version en service 4) tire les images par empreinte
# 5) redémarre la passerelle seule 6) /readyz + contrôles de sécurité, sinon retour arrière.
# Ne touche ni aux volumes, ni à Ollama, ni à Caddy, ni aux autres applications.
. "$(dirname "$0")/lib.sh"
manifest="${1:?manifeste de version}"
env="${2:?rec ou prd}"
[[ "${CONFIRM_DEPLOY:-}" == yes ]] || die "déploiement non confirmé (CONFIRM_DEPLOY=yes requis)"
mkdir -p state
umask 077
python3 scripts/release_gate.py "$manifest" --env "$env" --out "state/release-$env.next.env" \
  || die "porte de mise en production : REFUS (voir ci-dessus)"
bash scripts/10-backup.sh >/dev/null
# Version en service (vide au premier déploiement d'une version publiée).
current=$(compose ps -q gateway 2>/dev/null | xargs -r docker inspect --format '{{.Config.Image}}' 2>/dev/null || true)
printf 'GATEWAY_IMAGE=%s\n' "${current:-dsig-ai-gateway:${GATEWAY_TAG:-local}}" > state/release-rollback.env
set -a
# shellcheck disable=SC1090
. "state/release-$env.next.env"
set +a
docker pull -q "$GATEWAY_IMAGE" >/dev/null
[[ "$PROFILE" == enterprise ]] && docker pull -q "$ML_IMAGE" >/dev/null
compose up -d --no-build gateway
ok=0
for _ in $(seq 1 45); do
  curl -fsS "http://127.0.0.1:${GATEWAY_PORT}/readyz" >/dev/null 2>&1 && { ok=1; break; }
  sleep 2
done
if (( ok )) && bash scripts/05-security.sh; then
  mv "state/release-$env.next.env" "state/release-$env.env"
  log "DÉPLOIEMENT $env OK : $GATEWAY_IMAGE"
  exit 0
fi
log "ÉCHEC : retour à la version précédente"
set -a
# shellcheck disable=SC1091
. state/release-rollback.env
set +a
compose up -d --no-build gateway
for _ in $(seq 1 30); do
  curl -fsS "http://127.0.0.1:${GATEWAY_PORT}/readyz" >/dev/null 2>&1 && { log "RETOUR ARRIÈRE OK ($GATEWAY_IMAGE)"; exit 1; }
  sleep 2
done
die "retour arrière effectué mais readiness KO : intervention manuelle"
