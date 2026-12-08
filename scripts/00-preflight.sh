#!/usr/bin/env bash
# Controle des prerequis, en lecture seule.
# Correction V0.1 : le seuil "8 Gio disponibles" bloquait toujours le VPS
# (~5,6 Gio disponibles). Les seuils dependent maintenant du profil.
. "$(dirname "$0")/lib.sh"
need docker; need curl; need python3; need awk
docker compose version >/dev/null || die "docker compose v2 requis"
case "$PROFILE" in
  ultra-lite) MIN_MEM_GIB=3; MIN_DISK_GIB=10 ;;
  enterprise) MIN_MEM_GIB=5; MIN_DISK_GIB=20 ;;
  *) die "PROFILE inconnu : $PROFILE" ;;
esac
mem_kib=$(mem_available_kib)
disk_kib=$(df -Pk . | awk 'END{print $4}')
cpus=$(nproc)
log "profil=$PROFILE cpu=$cpus mem_dispo=$((mem_kib/1024)) Mio disque_libre=$((disk_kib/1024/1024)) Gio"
grep -qw avx2 /proc/cpuinfo && log "AVX2 : present" || log "ATTENTION : AVX2 absent, inference tres lente"
(( cpus >= 4 )) || die "moins de 4 vCPU"
(( mem_kib >= MIN_MEM_GIB*1024*1024 )) || die "moins de ${MIN_MEM_GIB} Gio de RAM disponible"
(( disk_kib >= MIN_DISK_GIB*1024*1024 )) || die "moins de ${MIN_DISK_GIB} Gio de disque libre"
# Le port local doit etre libre ou deja tenu par ce projet.
if ss -ltn 2>/dev/null | grep -q "127.0.0.1:${GATEWAY_PORT} "; then
  compose ps --format '{{.Service}}' 2>/dev/null | grep -qx gateway \
    || die "port 127.0.0.1:${GATEWAY_PORT} deja utilise par un autre service"
fi
log "PREFLIGHT PASS"
