#!/usr/bin/env bash
# Non-régression des SaaS DSIG hébergés sur le même VPS (lecture seule).
#   snapshot <nom>     : état des points de contrôle HTTP + conteneurs tiers
#   compare <a> <b>    : régression si un point passe de OK à KO ou si un
#                        conteneur tiers est arrêté, redémarré ou tué (OOM)
# Points de contrôle : config/saas-endpoints.txt (copie de l'exemple,
# une ligne "nom URL"). Une requête GET par point : ce n'est pas un test de charge.
. "$(dirname "$0")/lib.sh"
. "$(dirname "$0")/ovh-lib.sh"
ENDPOINTS="${SAAS_ENDPOINTS:-config/saas-endpoints.txt}"
mkdir -p state

snapshot() {
  local out="state/saas-$1.json" tmp
  tmp=$(mktemp)
  if [[ -f "$ENDPOINTS" ]]; then
    grep -vE '^\s*(#|$)' "$ENDPOINTS" | while read -r name url; do
      res=$(curl -sS -o /dev/null -m 10 -w '%{http_code} %{time_total}' "$url" 2>/dev/null) || res="000 10"
      echo "$name $res" >> "$tmp"
    done || true
  else
    log "ATTENTION : $ENDPOINTS absent, seuls les conteneurs sont comparés"
  fi
  containers_json others | python3 -c '
import json, sys
eps = {}
for line in open(sys.argv[1]):
    name, code, secs = line.split()
    eps[name] = {"code": int(code), "seconds": float(secs)}
print(json.dumps({"endpoints": eps, "containers": json.load(sys.stdin)}))' "$tmp" > "$out"
  rm -f "$tmp"
  log "instantané $out"
}

case "${1:-}" in
  snapshot) snapshot "${2:?nom}" ;;
  compare)  python3 scripts/measure.py saas-diff "state/saas-${2:?avant}.json" "state/saas-${3:?après}.json" ;;
  *) die "usage : $0 snapshot <nom> | compare <avant> <après>" ;;
esac
