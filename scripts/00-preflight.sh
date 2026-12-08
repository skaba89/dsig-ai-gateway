#!/usr/bin/env bash
# Controle des prerequis, en lecture seule.
# Correction V0.1 : le seuil "8 Gio disponibles" bloquait toujours le VPS
# (~5,6 Gio disponibles). Les seuils dependent maintenant du profil.
. "$(dirname "$0")/lib.sh"
need docker; need curl; need python3; need awk
docker compose version >/dev/null || die "docker compose v2 requis"
# V11 : le seuil mémoire n'est plus une constante (3 Gio etait INFERIEUR aux
# seules limites des conteneurs IA, 3,5 Gio) mais le budget calculé par
# scripts/membudget.py : limites des services + surcoût + réserve hôte.
case "$PROFILE" in
  ultra-lite) MIN_DISK_GIB=10 ;;
  enterprise) MIN_DISK_GIB=20 ;;
  *) die "PROFILE inconnu : $PROFILE" ;;
esac
mem_kib=$(mem_available_kib)
disk_kib=$(df -Pk . | awk 'END{print $4}')
cpus=$(nproc)
log "profil=$PROFILE cpu=$cpus mem_dispo=$((mem_kib/1024)) Mio disque_libre=$((disk_kib/1024/1024)) Gio"
grep -qw avx2 /proc/cpuinfo && log "AVX2 : present" || log "ATTENTION : AVX2 absent, inference tres lente"
# 4 vCPU exigés sur le VPS. PREFLIGHT_MIN_CPUS ne sert qu'à la répétition CI
# (runner 2 vCPU) : la dérogation est journalisée et ne qualifie pas OVH.
MIN_CPUS="${PREFLIGHT_MIN_CPUS:-4}"
(( MIN_CPUS < 4 )) && log "DÉROGATION : minimum vCPU abaissé à $MIN_CPUS (répétition hors VPS uniquement)"
(( cpus >= MIN_CPUS )) || die "moins de $MIN_CPUS vCPU"
budget=$(bash scripts/20-memory-budget.sh) || die "budget mémoire NO-GO : $budget"
log "budget mémoire GO : $budget"
(( disk_kib >= MIN_DISK_GIB*1024*1024 )) || die "moins de ${MIN_DISK_GIB} Gio de disque libre"
# Le port local doit etre libre ou deja tenu par ce projet.
if ss -ltn 2>/dev/null | grep -q "127.0.0.1:${GATEWAY_PORT} "; then
  compose ps --format '{{.Service}}' 2>/dev/null | grep -qx gateway \
    || die "port 127.0.0.1:${GATEWAY_PORT} deja utilise par un autre service"
fi
log "PREFLIGHT PASS"
