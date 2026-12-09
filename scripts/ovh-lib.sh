# shellcheck shell=bash
# Fonctions de qualification OVH (V11-A). A sourcer APRES lib.sh.
# Lecture seule : aucune fonction de ce fichier ne modifie un conteneur.

MEMINFO_FILE="${MEMINFO_FILE:-/proc/meminfo}"
PSI_FILE="${PSI_FILE:-/proc/pressure/memory}"

meminfo_kib() { awk -v k="$1:" '$1==k{print $2}' "$MEMINFO_FILE"; }

# Réserve mémoire (Mio) : max(3072, 10 % de MemTotal). Même formule et même
# plancher que membudget.py ; DSIG_RESERVE_MIN_MIB ne peut que le relever.
reserve_mib() {
  local total=$(( $(meminfo_kib MemTotal) / 1024 ))
  local floor=3072 pct=$(( total / 10 ))
  [[ "${DSIG_RESERVE_MIN_MIB:-}" =~ ^[0-9]+$ ]] && (( DSIG_RESERVE_MIN_MIB > floor )) && floor=$DSIG_RESERVE_MIN_MIB
  (( pct > floor )) && echo "$pct" || echo "$floor"
}

# Pression mémoire PSI "full avg10" (0 si le noyau ne l'expose pas).
psi_full_avg10() {
  [[ -r "$PSI_FILE" ]] || { echo 0; return; }
  awk '$1=="full"{for(i=2;i<=NF;i++) if($i ~ /^avg10=/){sub("avg10=","",$i); print $i}}' "$PSI_FILE"
}

# État des conteneurs en JSON : {"nom": {"running":bool,"restarts":n,"oom":bool}}
#   $1 = self  -> conteneurs de ce projet Compose
#   $1 = others -> tous les autres conteneurs en cours (SaaS DSIG)
containers_json() {
  local mode="$1" ids
  if [[ "$mode" == self ]]; then
    mapfile -t ids < <(docker ps -aq --filter "label=com.docker.compose.project=$PROJECT")
  else
    mapfile -t ids < <(docker ps -q)
  fi
  if (( ${#ids[@]} == 0 )); then echo '{}'; return; fi
  docker inspect --format \
    '{{.Name}}|{{index .Config.Labels "com.docker.compose.project"}}|{{.State.Running}}|{{.RestartCount}}|{{.State.OOMKilled}}' \
    "${ids[@]}" | python3 -c '
import json, sys
mode, project = sys.argv[1], sys.argv[2]
out = {}
for line in sys.stdin:
    name, proj, running, restarts, oom = line.strip().split("|")
    if mode == "others" and proj == project:
        continue
    out[name.lstrip("/")] = {"running": running == "true", "restarts": int(restarts), "oom": oom == "true"}
print(json.dumps(out))' "$mode" "$PROJECT"
}

# Mémoire consommée (Mio) par les conteneurs IA de ce projet, 0 s'ils sont arrêtés.
ai_running_mib() {
  local ids
  mapfile -t ids < <(docker ps -q --filter "label=com.docker.compose.project=$PROJECT")
  if (( ${#ids[@]} == 0 )); then echo 0; return; fi
  docker stats --no-stream --format '{{.MemUsage}}' "${ids[@]}" | python3 -c '
import sys
sys.path.insert(0, "scripts")
from measure import mem_usage_mib
print(int(sum(mem_usage_mib(l.split("/")[0]) for l in sys.stdin if l.strip())))'
}
