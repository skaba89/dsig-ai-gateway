#!/usr/bin/env bash
# Q08 - Rapport de resultats, maturite et GO/NO-GO a partir des preuves.
#   bash scripts/qualification/q08-report.sh [dossier_de_preuves ...]
. "$(dirname "$0")/qlib.sh"
dirs=("$@"); ((${#dirs[@]})) || dirs=("$EVIDENCE_DIR")
args=(); for d in "${dirs[@]}"; do args+=(--evidence "$d"); done
"$PY" "$QDIR/report.py" "${args[@]}" --out "${OUT:-$REPO/docs/qualification/RESULTATS.md}" \
  --json-out "${JSON_OUT:-$EVIDENCE_DIR/resultats.json}"
