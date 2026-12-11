# shellcheck shell=bash
# Fonctions communes. A sourcer : . "$(dirname "$0")/lib.sh"
# Principes : idempotent, jamais de suppression de volume, jamais de
# nettoyage Docker global, jamais d'action sur les autres projets Compose.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 1
PROJECT=dsig-ai-gateway
PROFILE="${PROFILE:-ultra-lite}"
export PROJECT PROFILE
log()  { printf '[%s] %s\n' "$(date -u +%H:%M:%SZ)" "$*"; }
die()  { printf 'STOP: %s\n' "$*" >&2; exit 1; }
need() { command -v "$1" >/dev/null 2>&1 || die "commande requise absente : $1"; }
compose() {
  if [[ "$PROFILE" == enterprise ]]; then
    docker compose -p "$PROJECT" -f compose.yaml -f compose.enterprise.yaml "$@"
  else
    docker compose -p "$PROJECT" -f compose.yaml "$@"
  fi
}
mem_available_kib() { awk '/MemAvailable:/{print $2}' /proc/meminfo; }
# Charge .env (variables non secretes : UID, modele, port) s'il existe.
# shellcheck disable=SC1091
if [[ -f .env ]]; then set -a; . ./.env; set +a; fi
GATEWAY_PORT="${GATEWAY_PORT:-18080}"
AI_MODEL="${AI_MODEL:-qwen3:4b-q4_K_M}"
export GATEWAY_PORT AI_MODEL
