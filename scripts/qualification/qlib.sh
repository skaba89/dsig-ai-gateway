# shellcheck shell=bash
# Fonctions communes aux scripts de qualification (Q01-Q08).
# A sourcer : . "$(dirname "$0")/qlib.sh"
#
# Garanties : jamais de `docker system/volume/image prune`, jamais de
# `docker volume rm`, jamais de `compose down -v`, aucune action sur un
# conteneur hors du projet Compose dsig-ai-gateway.
set -euo pipefail
QDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$QDIR/../.." && pwd)"
AI_PROJECT=dsig-ai-gateway
# Installation en service sur le VPS (Ultra-Lite V0.1, hors git).
LIVE_DIR="${LIVE_DIR:-/home/ubuntu/dsig-ai-gateway}"
EVIDENCE_DIR="${EVIDENCE_DIR:-$REPO/state/qualification}"
RESERVE_MIB="${QUAL_RESERVE_MIB:-3072}"
PY="${PYTHON:-python3}"
export AI_PROJECT LIVE_DIR EVIDENCE_DIR RESERVE_MIB PY

qlog()  { printf '[%s] %s\n' "$(date -u +%H:%M:%SZ)" "$*" >&2; }
qdie()  { printf 'STOP: %s\n' "$*" >&2; exit 1; }
qneed() { command -v "$1" >/dev/null 2>&1 || qdie "commande requise absente : $1"; }
qts()   { date -u +%Y%m%dT%H%M%SZ; }
mem_available_mib() { awk '/MemAvailable:/{print int($2/1024)}' /proc/meminfo; }

# Conteneurs (id) du SEUL projet IA, eventuellement filtres par service.
ai_containers() {
  local svc="${1:-}" filter=(--filter "label=com.docker.compose.project=$AI_PROJECT")
  [[ -n "$svc" ]] && filter+=(--filter "label=com.docker.compose.service=$svc")
  docker ps -aq "${filter[@]}"
}

# Arret securise des services IA uniquement (jamais rm, jamais down).
stop_ai_services() {
  local ids
  mapfile -t ids < <(docker ps -q --filter "label=com.docker.compose.project=$AI_PROJECT")
  ((${#ids[@]})) || { qlog "aucun service IA en marche"; return 0; }
  for id in "${ids[@]}"; do
    [[ "$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' "$id")" == "$AI_PROJECT" ]] \
      || qdie "refus : $id n'appartient pas a $AI_PROJECT"
  done
  docker stop -t 20 "${ids[@]}" >/dev/null
  qlog "services IA arretes : ${#ids[@]} conteneur(s)"
}

require_reserve() {
  local need_mib="${1:-0}" avail
  avail=$(mem_available_mib)
  (( avail - need_mib >= RESERVE_MIB )) \
    || qdie "RAM disponible ${avail} Mio - besoin ${need_mib} Mio < reserve ${RESERVE_MIB} Mio"
}

confirm() {
  # Exige CONFIRM=oui (non interactif) ou une saisie explicite.
  [[ "${CONFIRM:-}" == oui ]] && return 0
  [[ -t 0 ]] || qdie "$1 : relancer avec CONFIRM=oui"
  local r; read -r -p "$1 Taper 'oui' pour continuer : " r
  [[ "$r" == oui ]] || qdie "annule"
}
