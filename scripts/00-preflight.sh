#!/usr/bin/env bash
set -euo pipefail
command -v docker; docker compose version; command -v python3; command -v curl
free -h; df -h .; uptime; docker stats --no-stream
awk '/MemAvailable:/{if($2<8388608){print "STOP: moins de 8 Gio disponibles";exit 1}}' /proc/meminfo
[ "$(nproc)" -ge 4 ] || { echo 'STOP: moins de 4 CPU'; exit 1; }
[ "$(df -Pk . | awk 'END{print $4}')" -ge 20971520 ] || { echo 'STOP: moins de 20 Gio disque'; exit 1; }
