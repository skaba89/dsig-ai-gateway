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
"${args[@]}" config --format json 2>/dev/null | python3 -c '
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
    if [[ ${DSIG_INSPECT_DEMO_RUNTIME:-} == I_CONFIRM_SYNTHETIC_DEMO ]]; then
        actual=$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' "$id")
        [[ $actual == "$project" ]] || { echo 'Conteneur hors projet DEMO : refus' >&2; exit 2; }
        service=$(docker inspect --format '{{index .Config.Labels "com.docker.compose.service"}}' "$id")
        if [[ $role == contabo && ( $service == gateway || $service == ollama ) ]]; then
            # Only explicit fields; never emit the contents of .Config.Env or inspect documents.
            docker inspect --format '{{json .HostConfig.Memory}} {{json .HostConfig.NanoCpus}} {{json .HostConfig.NetworkMode}} {{json .NetworkSettings.Ports}}' "$id" |
                python3 -c '
import json,sys
memory,cpu,network,ports=sys.stdin.read().strip().split(" ",3)
ports=json.loads(ports); network=json.loads(network); service=sys.argv[1]
if network=="host":
    sys.exit("Refus: réseau hôte au runtime")
if service=="ollama" and any(v for v in (ports or {}).values()):
    sys.exit("Refus: Ollama a des ports publiés au runtime")
if service=="gateway" and any(p.get("HostIp") not in ("127.0.0.1","::1") for v in (ports or {}).values() for p in (v or [])):
    sys.exit("Refus: Gateway non loopback au runtime")
print(json.dumps({"service":service,"memory_limit_bytes":int(memory),"nano_cpus":int(cpu),"host_network":False,"ports":ports}))
' "$service"
            if [[ $service == gateway ]]; then
                docker inspect --format '{{range .Config.Env}}{{if or (eq (index (split . "=") 0) "AI_MODEL") (eq (index (split . "=") 0) "AI_ALLOWED_MODELS") (eq (index (split . "=") 0) "AI_NUM_THREAD")}}{{println .}}{{end}}{{end}}' "$id" |
                    python3 -c '
import json,re,sys
allowed={"AI_MODEL","AI_ALLOWED_MODELS","AI_NUM_THREAD"}; result={}
for line in sys.stdin:
    key,_,value=line.rstrip("\n").partition("=")
    if key in allowed:
        pattern=r"[0-9]{1,3}" if key=="AI_NUM_THREAD" else r"[a-zA-Z0-9./:_,-]{1,512}"
        result[key]=value if re.fullmatch(pattern,value) else None
print(json.dumps({"configured_gateway_env":result,"note":"explicit environment only, absent keys may use defaults"}))
'
            fi
        fi
    fi
done
printf 'Hôte: %s | CPU: %s\n' "$(hostname -s)" "$(nproc)"
free -m
printf 'Audit DEMO terminé. Aucun déploiement. Vérifier le tunnel et les garanties de cloisonnement avec le responsable exploitation.\n'
