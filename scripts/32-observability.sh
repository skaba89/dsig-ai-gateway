#!/usr/bin/env bash
# Observabilité (V17) : prépare les secrets, rend la configuration
# Alertmanager et démarre l'overlay. N'arrête ni ne modifie aucun autre service.
#   bash scripts/32-observability.sh render   # prépare seulement (sans démarrer)
#   bash scripts/32-observability.sh up       # prépare + démarre
. "$(dirname "$0")/lib.sh"
umask 077
mkdir -p state secrets
# Clé dédiée Prometheus : scope metrics:read uniquement, créée une seule fois.
if [[ ! -s secrets/prometheus_token ]]; then
  python3 scripts/keys.py add dsig-ops prometheus metrics:read | cut -f2 > secrets/prometheus_token
  log "clé Prometheus (metrics:read) créée dans secrets/prometheus_token"
fi
if [[ ! -s secrets/telegram_bot_token || -z "${TELEGRAM_CHAT_ID:-}" ]]; then
  log "Telegram non configuré : alertes visibles dans Alertmanager seulement"
  [[ -e secrets/telegram_bot_token ]] || : > secrets/telegram_bot_token   # jamais effacer un jeton existant
  chat="-1"
else
  [[ "$TELEGRAM_CHAT_ID" =~ ^-?[0-9]+$ ]] || die "TELEGRAM_CHAT_ID invalide"
  chat="$TELEGRAM_CHAT_ID"
fi
sed "s/\${TELEGRAM_CHAT_ID}/$chat/" deploy/observability/alertmanager.yml.tmpl > state/alertmanager.yml
chmod 644 state/alertmanager.yml
if [[ "${1:-render}" == up ]]; then
  docker compose -p "$PROJECT" -f compose.yaml -f compose.observability.yaml up -d \
    observability-init prometheus alertmanager node-exporter
  log "Prometheus : http://127.0.0.1:${PROMETHEUS_PORT:-19090} (tunnel SSH pour y accéder)"
fi
