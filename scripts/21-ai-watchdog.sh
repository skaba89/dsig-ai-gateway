#!/usr/bin/env bash
# Garde-fou mémoire : arrête UNIQUEMENT les services IA de ce projet
# (ollama, worker, ml-worker) si l'hôte manque de mémoire, pour protéger les
# SaaS DSIG. Ne touche jamais un autre projet, ne supprime rien.
#
# Déclenchement : CONSECUTIVE échantillons successifs (défaut 2) avec
#   MemAvailable < réserve (max(1 Gio, 10 % RAM))  OU  PSI full avg10 > PSI_FULL_MAX (défaut 10).
# La passerelle reste démarrée : /readyz passe à 503 et les SaaS basculent
# sur leur mode dégradé.
#
# Usage :
#   bash scripts/21-ai-watchdog.sh --once            # un échantillon (timer systemd)
#   bash scripts/21-ai-watchdog.sh --loop 15         # boucle, un échantillon / 15 s
#   DRY_RUN=1 bash scripts/21-ai-watchdog.sh --once  # journalise sans arrêter
. "$(dirname "$0")/lib.sh"
. "$(dirname "$0")/ovh-lib.sh"
AI_SERVICES=(ollama worker ml-worker)
CONSECUTIVE="${CONSECUTIVE:-2}"
PSI_FULL_MAX="${PSI_FULL_MAX:-10}"
STATE_DIR="${STATE_DIR:-state}"
mkdir -p "$STATE_DIR"
counter="$STATE_DIR/watchdog.count"
journal="$STATE_DIR/watchdog.log"

sample() {
  local avail reserve psi breach=0 reason="" n
  avail=$(( $(meminfo_kib MemAvailable) / 1024 ))
  reserve=$(reserve_mib)
  psi=$(psi_full_avg10)
  if (( avail < reserve )); then breach=1; reason="mem_available=${avail}MiB<reserve=${reserve}MiB"; fi
  if awk -v p="$psi" -v m="$PSI_FULL_MAX" 'BEGIN{exit !(p>m)}'; then
    breach=1; reason="${reason:+$reason,}psi_full_avg10=${psi}>${PSI_FULL_MAX}"
  fi
  n=$(cat "$counter" 2>/dev/null || echo 0)
  if (( breach )); then n=$((n + 1)); else n=0; fi
  echo "$n" > "$counter"
  if (( breach && n >= CONSECUTIVE )); then
    stop_ai "$reason" "$avail" "$reserve" "$psi"
    echo 0 > "$counter"
    return 3
  fi
  log "$( ((breach)) && echo alerte || echo ok) mem_available=${avail}MiB reserve=${reserve}MiB psi_full_avg10=${psi} consecutives=${n}/${CONSECUTIVE}"
}

stop_ai() {
  local running=() s
  for s in "${AI_SERVICES[@]}"; do
    if compose ps --status running --services 2>/dev/null | grep -qx "$s"; then running+=("$s"); fi
  done
  printf '{"ts":"%s","event":"memory_pressure","reason":"%s","mem_available_mib":%s,"reserve_mib":%s,"psi_full_avg10":%s,"stopped":"%s","dry_run":%s}\n' \
    "$(date -u +%FT%TZ)" "$1" "$2" "$3" "$4" "${running[*]}" "${DRY_RUN:-0}" >> "$journal"
  if (( ${#running[@]} == 0 )); then log "pression mémoire ($1) : aucun service IA en cours"; return; fi
  if [[ "${DRY_RUN:-0}" == 1 ]]; then
    log "DRY_RUN : aurait arrêté ${running[*]} ($1)"
  else
    log "ARRÊT des services IA ${running[*]} ($1)"
    compose stop "${running[@]}"
  fi
  if [[ -n "${NOTIFY_CMD:-}" ]]; then
    # Notification optionnelle (V17, ex. scripts/30-notify.sh) ; ne bloque jamais l'arrêt.
    $NOTIFY_CMD "DSIG AI Gateway : services IA arrêtés (${1})" || true
  fi
}

case "${1:---once}" in
  --once) sample ;;
  --loop)
    every="${2:-15}"
    while true; do sample || true; sleep "$every"; done ;;
  *) die "usage : $0 --once | --loop <secondes>" ;;
esac
