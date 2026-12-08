#!/usr/bin/env bash
# AUDIT EN LECTURE SEULE, a executer par l'exploitant sur le VPS.
# Ne demarre, n'arrete, ne supprime et ne modifie rien. Ne touche pas Caddy.
# Usage : bash scripts/00-audit-vps.sh > audit-$(date +%F).txt 2>&1
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
section() { printf '\n===== %s =====\n' "$1"; }
section "Hote";        date -u; uname -srm; nproc; grep -m1 -o 'avx2' /proc/cpuinfo || echo "avx2 absent"
section "Memoire";     free -h; grep -E 'MemAvailable|SwapTotal' /proc/meminfo
section "Disque";      df -h / .
section "Charge";      uptime
section "Docker";      docker version --format 'server {{.Server.Version}}'; docker compose version
section "Projets Compose (lecture)"; docker compose ls
section "Conteneurs (tous, lecture)"; docker ps --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}'
section "Consommation"; docker stats --no-stream --format 'table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}'
section "Passerelle : services"; docker compose -p dsig-ai-gateway ps 2>&1
section "Ollama : version";   docker compose -p dsig-ai-gateway exec -T ollama ollama --version 2>&1
section "Ollama : modeles installes"; docker compose -p dsig-ai-gateway exec -T ollama ollama list 2>&1
section "Ollama : modele charge"; docker compose -p dsig-ai-gateway exec -T ollama ollama ps 2>&1
section "Image Ollama"; docker compose -p dsig-ai-gateway images 2>&1
section "Passerelle : healthz"; curl -sS -m 5 http://127.0.0.1:${GATEWAY_PORT:-18080}/healthz; echo
section "Passerelle : readyz";  curl -sS -m 10 http://127.0.0.1:${GATEWAY_PORT:-18080}/readyz; echo
section "Fichiers secrets (droits, pas le contenu)"; ls -l secrets/ 2>&1
section "Volumes du projet"; docker volume ls --filter label=com.docker.compose.project=dsig-ai-gateway
echo; echo "FIN AUDIT (aucune modification effectuee)"
