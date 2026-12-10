#!/usr/bin/env bash
# Q07 - Qualification metier sur donnees synthetiques, sous garde-fou.
#   bash scripts/qualification/q07-business.sh                # toutes les taches, qwen3:0.6b + bge-m3
#   TASKS=rag,expenses LIMIT=10 bash scripts/qualification/q07-business.sh
#   OCR (profil Enterprise) : GATEWAY_URL=http://127.0.0.1:18080 QUAL_KEY=... TASKS=ocr ...
. "$(dirname "$0")/qlib.sh"
require_reserve 1536
mkdir -p "$EVIDENCE_DIR"
ts=$(qts)
args=(--tasks "${TASKS:-invoices,tenders,rag,expenses,forecast,anomalies,french,ocr}"
      --llm "${LLM:-qwen3:0.6b}" --limit "${LIMIT:-0}" --reserve-mib "$RESERVE_MIB"
      --out "$EVIDENCE_DIR/business-$ts.json")
[[ -n "${OLLAMA_URL:-}" ]] && args+=(--ollama-url "$OLLAMA_URL")
if [[ -n "${GATEWAY_URL:-}" && -n "${QUAL_KEY:-}" ]]; then
  "$PY" "$QDIR/make_datasets.py" --render-pdf --pdf-out "$EVIDENCE_DIR/pdf" >/dev/null
  args+=(--gateway-url "$GATEWAY_URL" --gateway-key-env QUAL_KEY --pdf-dir "$EVIDENCE_DIR/pdf")
fi
"$PY" "$QDIR/vps_guard.py" watch --enforce --interval 2 --until-file "$EVIDENCE_DIR/.business-$ts.done" \
  --log "$EVIDENCE_DIR/business-$ts-guard.jsonl" >/dev/null 2>&1 &
gp=$!
trap 'touch "$EVIDENCE_DIR/.business-$ts.done"; wait $gp 2>/dev/null || true; rm -f "$EVIDENCE_DIR/.business-$ts.done"' EXIT
"$PY" "$QDIR/business_eval.py" "${args[@]}"
