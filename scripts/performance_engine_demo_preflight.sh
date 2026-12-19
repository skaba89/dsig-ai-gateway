#!/usr/bin/env bash
# Audit strictement en lecture seule : ne lance, ne stoppe et ne modifie aucun service.
set -Eeuo pipefail
[[ $# -ge 5 ]] || { echo 'Usage: role(contabo|ovh) hostname projet-demo env-demo compose-demo [compose override...]' >&2; exit 2; }
role=$1; expected=$2; project=$3; envfile=$4; shift 4
[[ $role == contabo || $role == ovh ]] || exit 2
[[ $(hostname -s) == "$expected" ]] || { echo 'Hôte différent : refus' >&2; exit 2; }
[[ $project =~ ^[a-z0-9][a-z0-9_-]*-demo$ ]] || { echo 'Projet non DEMO : refus' >&2; exit 2; }
[[ -f $envfile ]] || exit 2
args=(docker compose --env-file "$envfile" -p "$project")
for file in "$@"; do [[ -f $file ]] || exit 2; args+=(-f "$file"); done
# La configuration peut contenir des secrets : jamais affichée, jamais sauvegardée.
"${args[@]}" config --format json | python3 -c '
import json,sys
r=json.load(sys.stdin); sv=r.get("services",{}); role=sys.argv[1]
for name,v in sv.items():
    if name=="ollama" and (v.get("ports") or v.get("network_mode")=="host"):
        sys.exit("Refus: Ollama expose un port ou réseau hôte")
    if role=="contabo" and name=="gateway":
        for p in v.get("ports",[]):
            if p.get("host_ip") not in ("127.0.0.1","::1"):
                sys.exit("Refus: port Gateway non loopback")
print("Configuration statique validée; services:", ", ".join(sorted(sv)))
' "$role"
# IDs locaux et état uniquement ; pas de docker inspect intégral ni de journaux.
"${args[@]}" ps --format 'table {{.Service}}\t{{.Image}}\t{{.State}}'
for id in $("${args[@]}" ps -q); do
    docker inspect --format '{{index .Config.Labels "com.docker.compose.service"}} {{.Image}}' "$id"
done
printf 'Hôte: %s | CPU: %s\n' "$(hostname -s)" "$(nproc)"
free -m
printf 'Audit DEMO terminé. Aucun déploiement. Vérifier le tunnel et les garanties de cloisonnement avec le responsable exploitation.\n'
