#!/usr/bin/env bash
# Inférence réelle + mesure mémoire pendant l'inférence + détection OOM.
# Prérequis : passerelle prête (04-gateway.sh), clé de scope "chat" dans
# QUALIFICATION_KEY. Produit state/inference-<horodatage>.json.
# Ce n'est PAS un test de charge : une requête à la fois, espacées.
. "$(dirname "$0")/lib.sh"
. "$(dirname "$0")/ovh-lib.sh"
ts=$(date -u +%Y%m%dT%H%M%SZ)
dir="state/inference-$ts"
mkdir -p "$dir"
reserve=$(reserve_mib)
containers_json self > "$dir/before.json"
start_epoch=$(date +%s)

# Échantillonneur : mémoire des conteneurs du projet + MemAvailable, chaque seconde.
(
  while true; do
    mapfile -t ids < <(docker ps -q --filter "label=com.docker.compose.project=$PROJECT")
    if (( ${#ids[@]} )); then
      docker stats --no-stream --format '{{.Name}} {{.MemUsage}}' "${ids[@]}" >> "$dir/stats.txt" 2>/dev/null
    fi
    meminfo_kib MemAvailable >> "$dir/meminfo.txt"
    sleep 1
  done
) &
sampler=$!
trap 'kill "$sampler" 2>/dev/null || true' EXIT

# Modèles qualifiés : QUALIFY_MODELS (ex. "qwen3:0.6b qwen3:1.7b"), défaut AI_MODEL.
read -r -a models <<< "${QUALIFY_MODELS:-$AI_MODEL}"
qualify_args=()
set +e
for m in "${models[@]}"; do
  out="$dir/qualify-${m//[:\/]/_}.json"
  GATEWAY_PORT="$GATEWAY_PORT" python3 scripts/qualify.py --runs "${RUNS:-3}" --model "$m" --out "$out"
  qualify_args+=(--qualify "$out")
done
set -e
kill "$sampler" 2>/dev/null || true
wait "$sampler" 2>/dev/null || true
containers_json self > "$dir/after.json"

# OOM noyau depuis le début de la mesure (peut exiger les droits de lecture du journal).
if journalctl -k --since "@$start_epoch" --no-pager >/dev/null 2>&1; then
  kernel_oom=$(journalctl -k --since "@$start_epoch" --no-pager | grep -ciE 'out of memory|oom-kill' || true)
else
  kernel_oom="unknown"
fi

set +e
python3 scripts/measure.py inference --stats "$dir/stats.txt" --meminfo "$dir/meminfo.txt" \
  --before "$dir/before.json" --after "$dir/after.json" "${qualify_args[@]}" \
  --reserve-mib "$reserve" > "$dir/summary.json"
set -e
python3 - "$dir/summary.json" "$kernel_oom" "state/inference-$ts.json" <<'EOF'
import json, sys
s = json.load(open(sys.argv[1]))
s["kernel_oom_events"] = sys.argv[2]
if sys.argv[2] not in ("0", "unknown"):
    s["problems"].append(f"OOM noyau : {sys.argv[2]} évènement(s)")
    s["verdict"] = "FAIL"
json.dump(s, open(sys.argv[3], "w"), ensure_ascii=False, indent=1)
print(json.dumps({k: s[k] for k in ("verdict", "peak_mem_mib", "min_mem_available_mib", "latency_s", "problems", "kernel_oom_events")}, ensure_ascii=False))
sys.exit(0 if s["verdict"] == "PASS" else 1)
EOF
