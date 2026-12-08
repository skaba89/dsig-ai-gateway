#!/usr/bin/env bash
# Budget mémoire du profil sur l'hôte (lecture seule). Sortie : JSON + code
#   0 = GO, 1 = NO-GO, 2 = erreur. Formule : scripts/membudget.py, docs/DEPLOY-OVH.md.
# Usage : PROFILE=ultra-lite bash scripts/20-memory-budget.sh
. "$(dirname "$0")/lib.sh"
. "$(dirname "$0")/ovh-lib.sh"
mkdir -p state
cfg=$(mktemp)
trap 'rm -f "$cfg"' EXIT
compose config --format json > "$cfg" 2>/dev/null || echo '{}' > "$cfg"
running=$(ai_running_mib 2>/dev/null || echo 0)
python3 scripts/membudget.py --profile "$PROFILE" --meminfo "$MEMINFO_FILE" \
  --compose-config "$cfg" --running-mib "$running"
