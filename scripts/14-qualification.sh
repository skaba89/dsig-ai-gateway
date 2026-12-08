#!/usr/bin/env bash
# Qualification locale : securite + inference reelle + mesures.
# Produit state/qualification-<horodatage>.json. Ce n'est PAS un test de charge.
. "$(dirname "$0")/lib.sh"
ts=$(date -u +%Y%m%dT%H%M%SZ)
bash scripts/05-security.sh
GATEWAY_PORT="$GATEWAY_PORT" python3 scripts/qualify.py --runs "${RUNS:-3}" --out "state/qualification-$ts.json"
compose ps
mapfile -t ids < <(compose ps -q)
docker stats --no-stream "${ids[@]}"
