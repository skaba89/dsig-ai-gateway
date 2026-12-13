#!/usr/bin/env bash
# Q02 + Q06 - Qualification des modeles sous garde-fou, avec non-regression.
#
#   bash scripts/qualification/q02-models.sh                    # qwen3:0.6b + bge-m3
#   CONCURRENCY=1,2 BURST=0 bash scripts/qualification/q02-models.sh  # sans rafale
#   MODELS=qwen3:4b bash scripts/qualification/q02-models.sh   # si le budget hote passe
#
# Etapes : 1) preverifications (Ollama du projet IA en marche, reserve 3 Gio)
# 2) reference du garde-fou 3) reference des applications (IA au repos)
# 4) banc sous surveillance (--enforce : decharge + arret IA si CRIT)
# 5) mesure des applications PENDANT le banc 6) verdict de non-regression.
# qwen3:8b est toujours refuse. Aucun test de charge : concurrence <= 4.
. "$(dirname "$0")/qlib.sh"
qneed docker
MODELS="${MODELS:-qwen3:0.6b,bge-m3:latest}"
RUNS="${RUNS:-3}"
ts=$(qts)
out="$EVIDENCE_DIR/run-$ts"
mkdir -p "$out"
chmod 700 "$out"

[[ ",$MODELS," == *",qwen3:8b,"* ]] && qdie "qwen3:8b est desactive sur ce VPS"
mapfile -t oll < <(docker ps -q --filter "label=com.docker.compose.project=$AI_PROJECT" \
  --filter "label=com.docker.compose.service=ollama")
if ((${#oll[@]} == 0)); then
  stopped=$(ai_containers ollama | head -1)
  [[ -n "$stopped" ]] || qdie "aucun conteneur ollama du projet $AI_PROJECT"
  [[ "${START_AI:-}" == oui ]] || qdie "Ollama du projet IA arrete. Relancer avec START_AI=oui pour le demarrer (seul ce conteneur est demarre)."
  require_reserve 1536
  qlog "demarrage du seul conteneur ollama existant ($stopped)"
  docker start "$stopped" >/dev/null
  for _ in $(seq 1 30); do docker exec "$stopped" ollama list >/dev/null 2>&1 && break; sleep 2; done
fi
require_reserve 0

qlog "1/5 reference garde-fou"
"$PY" "$QDIR/vps_guard.py" baseline --out "$out/guard-baseline.json" >/dev/null || true

if [[ -n "${NONREG_BASELINE:-}" ]]; then
  cp "$NONREG_BASELINE" "$out/nonreg-baseline.json"
else
  qlog "2/5 reference applications (IA au repos, ~1 min)"
  "$PY" "$QDIR/nonregression.py" snapshot --label baseline --out "$out/nonreg-baseline.json" >/dev/null
fi

qlog "3/5 surveillance active (reserve ${RESERVE_MIB} Mio)"
"$PY" "$QDIR/vps_guard.py" watch --enforce --baseline "$out/guard-baseline.json" --interval 2 \
  --until-file "$out/.done" --log "$out/guard-watch.jsonl" >"$out/guard-watch.out" 2>&1 &
guard_pid=$!
trap 'touch "$out/.done"; wait $guard_pid 2>/dev/null || true' EXIT

qlog "4/5 banc $MODELS (runs=$RUNS)"
bench_args=(--models "$MODELS" --runs "$RUNS" --reserve-mib "$RESERVE_MIB" --out "$out/bench.json")
[[ "${ALLOW_4B:-0}" == 1 ]] && bench_args+=(--allow-4b)
[[ -n "${CONCURRENCY:-}" ]] && bench_args+=(--concurrency "$CONCURRENCY")
[[ -n "${BURST:-}" ]] && bench_args+=(--burst "$BURST")
[[ -n "${OLLAMA_URL:-}" ]] && bench_args+=(--ollama-url "$OLLAMA_URL")
"$PY" "$QDIR/bench_models.py" "${bench_args[@]}" | tee "$out/bench.out" &
bench_pid=$!
sleep 20
qlog "5/5 mesure des applications pendant le banc"
"$PY" "$QDIR/nonregression.py" snapshot --label pendant-ia --out "$out/nonreg-during.json" >/dev/null || true
bench_rc=0
wait $bench_pid || bench_rc=$?
touch "$out/.done"
guard_rc=0
wait $guard_pid || guard_rc=$?
trap - EXIT

nonreg_rc=0
"$PY" "$QDIR/nonregression.py" compare "$out/nonreg-baseline.json" "$out/nonreg-during.json" \
  --out "$out/nonreg-verdict.json" || nonreg_rc=$?

qlog "preuves : $out"
qlog "banc=$bench_rc garde-fou=$guard_rc (2=mise en securite) non-regression=$nonreg_rc"
(( guard_rc == 2 )) && { cat "$out/guard-watch.out"; exit 2; }
exit $(( bench_rc || nonreg_rc ))
