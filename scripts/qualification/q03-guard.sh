#!/usr/bin/env bash
# Q03 - Protection du VPS.
#   q03-guard.sh check            # controle ponctuel (0 OK, 1 WARN, 2 CRIT)
#   q03-guard.sh watch [secs]     # surveillance continue avec mise en securite IA
#   q03-guard.sh stop-ai          # arret immediat des seuls services IA
#   q03-guard.sh systemd-units    # affiche service+timer (installation par l'exploitant)
# Reserve memoire : QUAL_RESERVE_MIB (defaut 3072 = 3 Gio, minimum impose).
. "$(dirname "$0")/qlib.sh"
mode="${1:-check}"
mkdir -p "$EVIDENCE_DIR"
case "$mode" in
  check)
    "$PY" "$QDIR/vps_guard.py" check ${ENFORCE:+--enforce} ;;
  watch)
    base="$EVIDENCE_DIR/guard-baseline-$(qts).json"
    "$PY" "$QDIR/vps_guard.py" baseline --out "$base" >/dev/null
    "$PY" "$QDIR/vps_guard.py" watch --enforce --baseline "$base" --interval 2 \
      --max-seconds "${2:-0}" --log "$EVIDENCE_DIR/guard-watch-$(qts).jsonl" ;;
  stop-ai)
    stop_ai_services ;;
  systemd-units)
    cat <<EOF
# /etc/systemd/system/dsig-ai-guard.service
[Unit]
Description=DSIG AI - garde-fou memoire (arret des seuls services IA)
After=docker.service
[Service]
Type=oneshot
User=$(id -un)
Environment=QUAL_RESERVE_MIB=$RESERVE_MIB
Environment=QUAL_CPU_CRIT_PCT=101
ExecStart=$PY $QDIR/vps_guard.py check --enforce --json
SuccessExitStatus=1 2

# /etc/systemd/system/dsig-ai-guard.timer
[Unit]
Description=DSIG AI - garde-fou toutes les minutes
[Timer]
OnBootSec=2min
OnUnitActiveSec=1min
AccuracySec=10s
[Install]
WantedBy=timers.target
EOF
    ;;
  *) qdie "mode inconnu : $mode" ;;
esac
