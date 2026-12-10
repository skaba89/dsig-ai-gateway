#!/usr/bin/env bash
# Q06 - Non-regression des applications DSIG (sondes legeres, lecture seule).
#   q06-nonregression.sh snapshot <label>          # 10 GET/cible a 1 req/s + etat des conteneurs
#   q06-nonregression.sh compare <base.json> <cur.json>
# Le scenario complet (reference -> IA active -> comparaison) est q02-models.sh.
. "$(dirname "$0")/qlib.sh"
mkdir -p "$EVIDENCE_DIR"
case "${1:-snapshot}" in
  snapshot) "$PY" "$QDIR/nonregression.py" snapshot --label "${2:-baseline}" \
              --out "$EVIDENCE_DIR/nonreg-${2:-baseline}-$(qts).json" ;;
  compare)  "$PY" "$QDIR/nonregression.py" compare "${2:?base}" "${3:?courant}" \
              --out "$EVIDENCE_DIR/nonreg-verdict-$(qts).json" ;;
  *) qdie "usage : $0 snapshot <label> | compare <base> <courant>" ;;
esac
