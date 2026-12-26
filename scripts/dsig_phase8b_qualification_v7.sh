#!/usr/bin/env bash
# FINAL99 V7.3: disposable qualification only. No deployment.
set -Eeuo pipefail
umask 077
export LC_ALL=C NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost
unset DATABASE_URL DATABASE_URL_FILE REDIS_URL TEST_OWNER_DATABASE_URL TEST_REDIS_URL \
  DSIG_KEYS_FILE OLLAMA_URL AI_MODEL AI_ALLOWED_MODELS MODELS_FILE DSIG_BENCHMARK_KEYS \
  MIGRATION_DATABASE_URL MIGRATION_DATABASE_URL_FILE GITHUB_ACTIONS DOCKER_HOST DOCKER_CONTEXT DOCKER_API_VERSION \
  COMPOSE_PROJECT_NAME PGHOST PGHOSTADDR PGPORT PGDATABASE PGUSER PGPASSWORD PGSERVICE PGSERVICEFILE PGOPTIONS
PROD=/opt/dsig-ai-gateway/source
PROD_SHA=79c05ff63a5992e4af270dcae8190fe3f0d5e497
PROD_OLLAMA=dsig-ai-gateway-ollama-1
PROD_GATEWAY=dsig-ai-gateway-gateway-1
REMOTE=https://github.com/skaba89/dsig-ai-gateway.git
REPORT_ROOT=/opt/dsig-perf-demo/reports
MODEL=gsp-qwen3:1.7b
PG_IMAGE=pgvector/pgvector:1.0.0-pg17
VK_IMAGE=valkey/valkey:8.1.12-alpine
ALLOW_PULL=${ALLOW_PULL:-0}
SELF=$(realpath "$0")
STAGES=(static integration historical independent runtime multimodel gsp)
PREFLIGHT_ONLY=0
SHA=""
STAGE=all
REPORT=""
usage() {
  cat <<'HELP'
Usage: bash dsig_phase8b_qualification_v7.sh --sha FULL_COMMIT [--stage all|static|integration|historical|independent|runtime|multimodel|gsp] [--report /opt/dsig-perf-demo/reports/phase8b-v7-...]
A new report is created by default. To resume, pass the exact report directory and SHA.
ALLOW_PULL=1 permits missing disposable Docker images only. No model downloads.
GSP stage requires isolated synthetic staging parameters and credentials; see V7 documentation.
No deployment, automatic merge, production secret access, or global Docker cleanup.
HELP
}
if [[ ${1:-} == --help ]]; then usage; exit 0; fi
while (( $# )); do
  case "$1" in
    --preflight-only) PREFLIGHT_ONLY=1; shift ;;
    --sha) SHA=${2:?}; shift 2 ;;
    --stage) STAGE=${2:?}; shift 2 ;;
    --report) REPORT=${2:?}; shift 2 ;;
    *) usage; exit 2 ;;
  esac
done
[[ "$SHA" =~ ^[0-9a-f]{40}$ && "$ALLOW_PULL" =~ ^[01]$ ]] || { usage; exit 2; }
[[ "$STAGE" =~ ^(all|static|integration|historical|independent|runtime|multimodel|gsp)$ ]] || { usage; exit 2; }
[[ "$(id -u)" == 0 && "$(hostname -s)" == dsig-ai-node-01 && -S /var/run/docker.sock ]] || {
  echo "STOP: expected root on dsig-ai-node-01 with local Docker"; exit 2;
}
for x in git docker python3.12 curl flock sha256sum df awk realpath setsid timeout tesseract; do
  command -v "$x" >/dev/null || { echo "Missing command: $x"; exit 2; }
done
docker() { env -u ALL_PROXY -u all_proxy -u HTTP_PROXY -u http_proxy -u HTTPS_PROXY -u https_proxy /usr/bin/docker --host unix:///var/run/docker.sock "$@"; }
snapshot() {
  local data
  data=$(timeout 15 env -u ALL_PROXY -u all_proxy -u HTTP_PROXY -u http_proxy -u HTTPS_PROXY -u https_proxy /usr/bin/docker --host unix:///var/run/docker.sock inspect --format '{{.Name}} {{.Id}} {{.State.StartedAt}} {{.RestartCount}} {{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}} {{.Image}}' "$PROD_OLLAMA" "$PROD_GATEWAY") || return 1
  grep -q "^/$PROD_OLLAMA .* running healthy " <<<"$data" || return 1
  grep -q "^/$PROD_GATEWAY .* running healthy " <<<"$data" || return 1
  [[ "$(GIT_OPTIONAL_LOCKS=0 git -C "$PROD" rev-parse HEAD)" == "$PROD_SHA" ]] || return 1
  printf '%s\n%s\n' "$data" "$PROD_SHA"
  GIT_OPTIONAL_LOCKS=0 git -C "$PROD" status --porcelain=v1 --untracked-files=no
}
preflight() {
  local ram cpu disk droot docker_disk
  ram=$(awk '/^MemAvailable:/{print int($2/1024)}' /proc/meminfo)
  cpu=$(nproc)
  disk=$(df -Pk "$REPORT" | awk 'END{print int($4/1024)}')
  droot=$(docker info --format '{{.DockerRootDir}}')
  docker_disk=$(df -Pk "$droot" | awk 'END{print int($4/1024)}')
  printf 'available_ram_mib=%s cpu=%s report_disk_mib=%s docker_disk_mib=%s\n' "$ram" "$cpu" "$disk" "$docker_disk"
  if [[ ${V77_STRICT:-0} == 1 ]]; then
    (( ram >= 12288 && cpu >= 8 && disk >= 20480 && docker_disk >= 20480 )) || return 1
    awk '$1 >= 7 {exit 1}' /proc/loadavg || return 1
    awk '/^pswpout / {exit ($2 > baseline_swap)}' baseline_swap="$BASE_SWAP" /proc/vmstat || return 1
  fi
  (( ram >= 10240 && cpu >= 4 && disk >= 8192 && docker_disk >= 8192 ))
}
BASE_SWAP=$(awk '/^pswpout / {print $2}' /proc/vmstat)
mkdir -p "$REPORT_ROOT"
exec 9>"$REPORT_ROOT/.phase8b-final99.lock"
flock -n 9 || { echo "Another qualification is running"; exit 2; }
if [[ -z "$REPORT" ]]; then
  REPORT=$(mktemp -d "$REPORT_ROOT/phase8b-v7-$(date -u +%Y%m%dT%H%M%SZ)-XXXXXX")
else
  [[ "$REPORT" == "$REPORT_ROOT"/phase8b-v7-* && -d "$REPORT" && ! -L "$REPORT" && "$(realpath "$REPORT")" == "$REPORT" ]] || {
    echo "Invalid resume directory"; exit 2;
  }
  [[ "$(stat -c '%u:%a' "$REPORT")" == 0:700 ]] || { echo "Unsafe report ownership"; exit 2; }
fi
echo "Report directory: $REPORT"
WORK="$REPORT/work"
REPO="$WORK/candidate"
PY="$WORK/venv/bin/python"
mkdir -p "$WORK"
LIVE="$REPORT/current"
mkdir -p "$LIVE"
snapshot > "$LIVE/production-before.txt" 2> "$LIVE/production-before.stderr" || {
  echo "STOP: initial production snapshot failed; see $LIVE/production-before.stderr"; exit 1;
}
early_finish() {
  local rc=$?
  trap - EXIT
  if ! snapshot > "$LIVE/production-after.txt" || ! cmp -s "$LIVE/production-before.txt" "$LIVE/production-after.txt"; then
    echo "STOP: production health/identity changed during initialization"; rc=1
  fi
  exit "$rc"
}
trap early_finish EXIT
preflight
if (( PREFLIGHT_ONLY )); then exit 0; fi
# The run binds the immutable SHA, exact launcher and baseline.
printf '%s\n%s\n%s\n' "$SHA" "$PROD_SHA" "$(sha256sum "$SELF" | cut -d' ' -f1)" > "$LIVE/identity"
if [[ -f "$REPORT/identity" ]]; then
  cmp "$LIVE/identity" "$REPORT/identity" || { echo "Resume identity changed; start new report"; exit 2; }
else
  cp "$LIVE/identity" "$REPORT/identity"
fi
if [[ ! -d "$REPO/.git" ]]; then
  git init -q "$REPO"
  git -C "$REPO" remote add origin "$REMOTE"
  git -C "$REPO" fetch --no-tags origin "$SHA"
  git -C "$REPO" checkout --detach "$SHA"
fi
[[ "$(git -C "$REPO" rev-parse HEAD)" == "$SHA" ]] || exit 2
git -C "$REPO" merge-base --is-ancestor d7ce7d632895318cc12bcb05504a18c8217d8645 "$SHA" || exit 2
git -C "$REPO" diff --check d7ce7d632895318cc12bcb05504a18c8217d8645 HEAD
[[ -z "$(git -C "$REPO" status --porcelain --untracked-files=no)" ]] || { echo "Dirty candidate"; exit 2; }
# Compare committed launcher against the file invoked, not a local untracked modification.
cmp "$SELF" "$REPO/scripts/dsig_phase8b_qualification_v7.sh" || { echo "Launcher differs from candidate"; exit 2; }
cd "$REPO"
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$REPO/app:$REPO/tests" PYTEST_ADDOPTS=""
# Use a private fresh venv. A missing or changed requirements manifest invalidates all stage evidence.
req=$(sha256sum app/requirements.txt app/requirements-dev.txt ml/requirements.txt | sha256sum | cut -d' ' -f1)
if [[ ! -x "$PY" || ! -f "$WORK/requirements.sha" || "$(cat "$WORK/requirements.sha")" != "$req" ]]; then
  [[ ! -e "$WORK/venv" ]] || { echo "Venv incomplete/changed; use a new report"; exit 2; }
  python3.12 -m venv "$WORK/venv"
  "$PY" -m pip install --disable-pip-version-check --no-cache-dir -r app/requirements-dev.txt -r ml/requirements.txt > "$LIVE/dependencies.log" 2>&1
  "$PY" -m pip check
  printf '%s\n' "$req" > "$WORK/requirements.sha"
fi
"$PY" -m pip check
"$PY" -m pip freeze --all | sort > "$LIVE/packages.txt"
"$PY" -VV > "$LIVE/python.txt" 2>&1
tesseract --version > "$LIVE/tesseract.txt"
tesseract --list-langs > "$LIVE/tesseract-langs.txt" 2>&1
grep -qx fra "$LIVE/tesseract-langs.txt" && grep -qx eng "$LIVE/tesseract-langs.txt" || {
  echo "STOP: French and English OCR languages required"; exit 2;
}
git rev-parse HEAD 'HEAD^{tree}' > "$LIVE/git.txt"
git ls-files -z tests/qualification/gsp_cases | xargs -0 -r sha256sum > "$LIVE/corpus.sha256"
# All stages conservatively depend on exact tree, launcher, workflow config, environment and corpus.
COMMON=$(sha256sum "$LIVE"/{identity,packages.txt,python.txt,tesseract.txt,tesseract-langs.txt,git.txt,corpus.sha256} | sha256sum | cut -d' ' -f1)
get_image() {
  if ! docker image inspect "$1" >/dev/null 2>&1; then
    [[ "$ALLOW_PULL" == 1 ]] || { echo "Missing image $1; authorize only disposable images with ALLOW_PULL=1"; return 1; }
    docker pull "$1" || return 1
  fi
}
image_id() { docker image inspect --format '{{.Id}}' "$1"; }
stamp=$(date -u +%Y%m%dT%H%M%SZ)
PROJECT="v72-${stamp,,}-${REPORT##*-}-demo"
PROJECT=${PROJECT,,}
CONTAINERS=() NETWORKS=()
IMAGE=""
ACTIVE_PID=""
GUARD_TRIPPED=0
cleanup_resources() {
  local id fail=0
  for id in "${CONTAINERS[@]}"; do docker rm -f "$id" >/dev/null 2>&1 || fail=1; done
  for id in "${NETWORKS[@]}"; do docker network rm "$id" >/dev/null 2>&1 || fail=1; done
  CONTAINERS=() NETWORKS=()
  unset DSIG_BENCHMARK_KEYS TEST_OWNER_DATABASE_URL TEST_REDIS_URL DSIG_PHASE8B_ISOLATED_SERVICES
  return "$fail"
}
finish() {
  local rc=$?
  trap - EXIT INT TERM
  if [[ -n "$ACTIVE_PID" ]]; then
    kill -TERM -- "-$ACTIVE_PID" 2>/dev/null || true
    wait "$ACTIVE_PID" 2>/dev/null || true
  fi
  cleanup_resources || rc=1
  if [[ -n "$IMAGE" ]]; then docker image rm "$IMAGE" >/dev/null 2>&1 || rc=1; fi
  if [[ -n "${RUNTIME:-}" && "$RUNTIME" == "$WORK"/runtime-* ]]; then rm -rf -- "$RUNTIME" || rc=1; fi
  if snapshot > "$LIVE/production-after.txt" && cmp -s "$LIVE/production-before.txt" "$LIVE/production-after.txt"; then
    echo "Production snapshot: unchanged"
  else
    echo "STOP: production health/identity changed"; rc=1
  fi
  [[ "$GUARD_TRIPPED" == 0 ]] || rc=1
  echo "Report directory: $REPORT"
  echo "Enterprise verdict: NO-GO until external SaaS, historical 50, review and all required evidence are approved."
  exit "$rc"
}
trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
guard() {
  local current ram
  current=$(snapshot 2>> "$LIVE/guard.stderr") || {
    printf '%s snapshot unavailable\n' "$(date -u +%FT%TZ)" >> "$LIVE/guard.stderr"; return 1;
  }
  [[ "$current" == "$(cat "$LIVE/production-before.txt")" ]] || {
    printf '%s production snapshot mismatch\n' "$(date -u +%FT%TZ)" >> "$LIVE/guard.stderr"; return 1;
  }
  ram=$(awk '/^MemAvailable:/{print int($2/1024)}' /proc/meminfo)
  if [[ ${V77_STRICT:-0} == 1 ]]; then
    (( SECONDS - STAGE_STARTED < 7200 )) || return 1
    preflight >> "$LIVE/capacity.log" || return 1
  fi
  (( ram >= 3072 ))
}
# Long-running test commands run in their own process group. Stop that group, not production,
# on any production-health/identity change or reserve breach. Never retry a failing gate.
run() {
  local rc=0
  guard || { GUARD_TRIPPED=1; return 1; }
  setsid env -u ALL_PROXY -u all_proxy -u HTTP_PROXY -u http_proxy -u HTTPS_PROXY -u https_proxy "$@" & ACTIVE_PID=$!
  while kill -0 "$ACTIVE_PID" 2>/dev/null; do
    if ! guard; then
      GUARD_TRIPPED=1
      kill -TERM -- "-$ACTIVE_PID" 2>/dev/null || true
      # Give Python and Docker wrappers time to release their own isolated resources.
      sleep 20
      kill -KILL -- "-$ACTIVE_PID" 2>/dev/null || true
      break
    fi
    sleep 3
  done
  wait "$ACTIVE_PID" || rc=$?
  ACTIVE_PID=""
  if ! guard; then GUARD_TRIPPED=1; return 1; fi
  [[ "$GUARD_TRIPPED" == 0 && "$rc" == 0 ]]
}
gate() {
  local name=$1; shift
  echo "===== $name ====="
  if run "$@" > "$OUT/$name.log" 2>&1; then
    echo "PASS: $name"
  else
    echo "FAIL: $name (see $OUT/$name.log)"
    return 1
  fi
}
port_of() {
  local p
  p=$(docker port "$1" "$2" | sed -n 's/^127\.0\.0\.1:\([0-9][0-9]*\)$/\1/p')
  [[ "$p" =~ ^[0-9]+$ ]] || return 1
  printf '%s' "$p"
}
# The external GSP gate / multimodel / runtime are deliberately never reused: external
# model bytes, transient host state, and fixture authorization require new observations.
fingerprint() {
  local stage=$1
  printf '%s\n%s\n' "$COMMON" "$stage"
  case "$stage" in
    integration)
      for img in "$PG_IMAGE" "$VK_IMAGE" prom/prometheus:v3.16.0 prom/alertmanager:v0.35.1; do
        get_image "$img" >&2 || return 1
        image_id "$img" || return 1
      done ;;
  esac
  case "$stage" in
    integration|historical|independent|runtime|multimodel|gsp)
      [[ -f "$REPORT/static/pass.sha" ]] && cat "$REPORT/static/pass.sha" || return 1 ;;
  esac
  case "$stage" in
    runtime|multimodel|gsp)
      [[ -f "$REPORT/integration/pass.sha" ]] && cat "$REPORT/integration/pass.sha" || return 1 ;;
  esac
}
verify_evidence() {
  local stage=$1 expected actual manifest
  [[ -f "$REPORT/$stage/pass.sha" && -f "$REPORT/$stage/evidence.sha256" ]] || return 1
  expected=$(fingerprint "$stage" | sha256sum | cut -d' ' -f1) || return 1
  actual=$(sed -n '1p' "$REPORT/$stage/pass.sha")
  manifest=$(sed -n '2p' "$REPORT/$stage/pass.sha")
  [[ "$expected" == "$actual" && "$manifest" == "$(sha256sum "$REPORT/$stage/evidence.sha256" | cut -d' ' -f1)" ]] || return 1
  (cd "$REPORT/$stage" && sha256sum --strict -c --status evidence.sha256)
}
mark_pass() {
  (cd "$OUT" && find . -maxdepth 1 -type f ! -name evidence.sha256 ! -name pass.sha -print0 | sort -z | xargs -0 -r sha256sum > evidence.sha256)
  printf '%s\n%s\n' "$KEY" "$(sha256sum "$OUT/evidence.sha256" | cut -d' ' -f1)" > "$OUT/pass.sha"
}
static_stage() {
  gate ruff "$WORK/venv/bin/ruff" check . || return 1
  gate sast "$WORK/venv/bin/bandit" -q -c pyproject.toml -r app ml || return 1
  gate unit "$PY" -m pytest -q -m 'not integration' --ignore=tests/ml --ignore=tests/rag_eval --junitxml="$OUT/unit.xml" || return 1
  gate openapi "$PY" scripts/export_openapi.py || return 1
  git diff --exit-code docs/openapi.json || return 1
  gate sdk_types "$PY" scripts/gen_sdk_types.py || return 1
  git diff --exit-code sdk/ || return 1
  gate sdk_python "$PY" -m pytest -q tests/sdk --junitxml="$OUT/sdk.xml" || return 1
  [[ -z "$(git status --porcelain --untracked-files=no)" ]] || return 1
}
integration_stage() {
  local pg_id vk_id pw pg_port vk_port
  local pg_pin vk_pin
  pg_pin=$(image_id "$PG_IMAGE") || return 1
  vk_pin=$(image_id "$VK_IMAGE") || return 1
  docker network create --opt com.docker.network.bridge.enable_ip_masquerade=false "$PROJECT-db" >/dev/null || return 1
  NETWORKS+=("$PROJECT-db")
  pw=$("$PY" -c 'import secrets; print(secrets.token_hex(24))') || return 1
  pg_id=$(docker run -d --pull=never --name "$PROJECT-pg" --network "$PROJECT-db" --cpus=0.5 --memory=1g --pids-limit=256 \
    --tmpfs /var/lib/postgresql/data:rw,size=768m,mode=0700 -e POSTGRES_USER=dsig_owner -e POSTGRES_DB=dsig_phase8b_security \
    -e "POSTGRES_PASSWORD=$pw" -p 127.0.0.1::5432 "$pg_pin") || return 1
  CONTAINERS+=("$pg_id")
  vk_id=$(docker run -d --pull=never --name "$PROJECT-valkey" --network "$PROJECT-db" --cpus=0.25 --memory=256m --pids-limit=128 \
    -p 127.0.0.1::6379 "$vk_pin" valkey-server --save '' --appendonly no) || return 1
  CONTAINERS+=("$vk_id")
  for _ in {1..60}; do guard || return 1; docker exec "$pg_id" pg_isready -U dsig_owner -d dsig_phase8b_security && break; sleep 1; done
  docker exec "$pg_id" pg_isready -U dsig_owner -d dsig_phase8b_security || return 1
  for _ in {1..40}; do guard || return 1; docker exec "$vk_id" valkey-cli ping | grep -qx PONG && break; sleep 1; done
  docker exec "$vk_id" valkey-cli ping | grep -qx PONG || return 1
  pg_port=$(port_of "$pg_id" 5432/tcp) || return 1
  vk_port=$(port_of "$vk_id" 6379/tcp) || return 1
  export TEST_OWNER_DATABASE_URL="postgresql+psycopg://dsig_owner:$pw@127.0.0.1:$pg_port/dsig_phase8b_security"
  export TEST_REDIS_URL="redis://127.0.0.1:$vk_port/15" DSIG_PHASE8B_ISOLATED_SERVICES=1
  gate integration "$PY" -m pytest -m integration -q -rs --junitxml="$OUT/integration.xml" tests/integration || return 1
  "$PY" - "$OUT/integration.xml" <<'PYXML' || return 1
import sys
import xml.etree.ElementTree as ET
root = ET.parse(sys.argv[1]).getroot()
suites = [root] if root.tag == "testsuite" else list(root.findall("testsuite"))
assert suites and sum(int(s.get("tests", 0)) for s in suites) > 0
assert all(int(s.get(k, 0)) == 0 for s in suites for k in ("skipped", "errors", "failures"))
PYXML
  if [[ ${V77_STRICT:-0} == 1 ]]; then
    gate v77_restore bash scripts/v77_restore.sh "$pg_id" "$PROJECT" "$pg_pin" || return 1
  fi
  cleanup_resources
}
historical_stage() {
  # No inference is needed if the V7 hybrid resolves the complete historical-100 corpus.
  gate historical "$PY" scripts/qualification/gsp_phase8b_eval.py --mode deterministic --out "$OUT/EXTRACTION_QUALIFICATION_REPORT.json"
}
independent_stage() {
  gate independent "$PY" scripts/qualification/gsp_v72_independent_eval.py --mode evaluate --out "$OUT/independent.json"
}
multimodel_stage() {
  preflight || return 1
  local -a load_args=()
  if [[ ${V77_STRICT:-0} == 1 && ${V77_MAX_CONCURRENCY:-2} != 2 ]]; then
    [[ ${V77_MAX_CONCURRENCY} =~ ^[48]$ ]] || return 1
    load_args=(--max-concurrency "$V77_MAX_CONCURRENCY")
  fi
  if [[ ${V77_STRICT:-0} == 1 ]]; then
    # Reserve one minute for candidate cleanup under the supervisor's two-hour cap.
    local remaining=$((7200 - (SECONDS - STAGE_STARTED) - 60))
    (( remaining > 0 )) || return 1
    export V77_STAGE_SECONDS="$remaining"
  fi
  gate multimodel "$PY" scripts/qualification/v7_multimodel.py --source "$PROD_OLLAMA" --output "$OUT/MULTIMODEL_BENCHMARK.json" "${load_args[@]}"
}
gsp_stage() {
  # No external production credentials or URLs; require explicit dedicated test setup.
  [[ -n "${V7_GSP_PROJECT:-}" && -n "${V7_GSP_FIXTURE:-}" ]] || {
    echo "NOT_EXECUTED: isolated GSP fixture and test credentials unavailable"; return 1;
  }
  gate gsp "$PY" scripts/qualification/v7_gsp_e2e.py --project "$V7_GSP_PROJECT" \
    --school-container "${V7_GSP_SCHOOL_CONTAINER:?}" --offline-container "${V7_GSP_OFFLINE_CONTAINER:?}" \
    --gateway-container "${V7_GSP_GATEWAY_CONTAINER:?}" --school-url "${V7_GSP_SCHOOL_URL:?}" \
    --offline-url "${V7_GSP_OFFLINE_URL:?}" --fixture "$V7_GSP_FIXTURE" --expected-model "${V7_GSP_MODEL:?}" \
    --output "$OUT/GSP_E2E_REPORT.json" --confirm-isolated-synthetic
}
runtime_stage() {
  local OLLAMA_IMAGE OLLAMA_ID GW_ID OLLAMA_PORT GW_PORT OLLAMA_URL_LOCAL GW_URL_LOCAL
  RUNTIME=$(mktemp -d "$WORK/runtime-XXXXXX") || return 1
  preflight || return 1
  OLLAMA_IMAGE=$(docker inspect --format '{{.Image}}' "$PROD_OLLAMA") || return 1
  gate verified_model_copy "$PY" scripts/qualification/v7_model_store.py --source "$PROD_OLLAMA" --model "$MODEL" \
    --destination "$RUNTIME/model-copy" --output "$OUT/model-copy.json" || return 1
  # Use only the verified candidate copy, with private volatile Ollama state.
  [[ -d "$RUNTIME/model-copy" && "$(realpath "$RUNTIME/model-copy")" == "$RUNTIME/model-copy" ]] || return 1
  get_image python:3.12-slim || return 1
  image_id python:3.12-slim > "$OUT/base-image.txt" || return 1
  IMAGE="$PROJECT-gateway:qualification"
  gate gateway_image /usr/bin/docker --host unix:///var/run/docker.sock build --pull=false -t "$IMAGE" app || return 1
  image_id "$IMAGE" > "$OUT/gateway-image.txt" || return 1
  gate image_permissions_smoke /usr/bin/docker --host unix:///var/run/docker.sock run --rm --pull=never --network none \
    --user 10001:10001 --read-only --tmpfs /tmp:rw,size=64m --cap-drop ALL --security-opt no-new-privileges:true \
    --memory=512m --cpus=0.5 --entrypoint python "$IMAGE" -c 'import os; from pathlib import Path; import gateway.main
assert os.getuid()==10001
for p in Path("/app/gateway").rglob("*"):
    if p.is_file(): assert os.access(p,os.R_OK) and not os.access(p,os.W_OK) and p.stat().st_uid==0
    elif p.is_dir(): assert os.access(p,os.R_OK|os.X_OK)
print("PASS: non-root import and file permissions")' || return 1
  docker network create --internal --label "dsig.qualification=$PROJECT" "$PROJECT-private" >/dev/null || return 1
  NETWORKS+=("$PROJECT-private")
  docker network create --opt com.docker.network.bridge.enable_ip_masquerade=false \
    --label "dsig.qualification=$PROJECT" "$PROJECT-ingress" >/dev/null || return 1
  NETWORKS+=("$PROJECT-ingress")
  # Isolated credentials/registry. Only hash file bind-mounted, temporary secrets not reported.
  "$PY" - "$RUNTIME" "$MODEL" <<'PYKEYS' || return 1
import hashlib, json, pathlib, secrets, sys
p=pathlib.Path(sys.argv[1]); model=sys.argv[2]
keys=[secrets.token_urlsafe(36),secrets.token_urlsafe(36)]
(p/"bench-keys.json").write_text(json.dumps(keys))
(p/"keys.json").write_text(json.dumps({"version":2,"credentials":[
    {"id":f"qual-{i}","tenant":f"qual-{i}","app":"gsp-qualification","scopes":["chat"],
     "sha256":hashlib.sha256(key.encode()).hexdigest()} for i,key in enumerate(keys)
  ]}))
(p/"registry.json").write_text(json.dumps({"models":[{"name":model,"engine":"ollama","tasks":["chat"],
      "licence":"qualification only; provenance review pending","memory_mib":2500,
      "enabled":True,"fallback":None,"default_for":["chat"]}]}))
for name in ("keys.json","registry.json"):
    (p/name).chmod(0o444)
PYKEYS
  OLLAMA_ID=$(docker run -d --pull=never --name "$PROJECT-ollama" \
    --label "com.docker.compose.project=$PROJECT" --label com.docker.compose.service=ollama \
    --network "$PROJECT-ingress" --cpus=2.0 --memory=4g --pids-limit=512 --security-opt no-new-privileges:true \
    --mount type=tmpfs,destination=/root/.ollama,tmpfs-size=16777216 \
    --mount "type=bind,source=$RUNTIME/model-copy,target=/candidate-models,readonly,bind-recursive=disabled" \
    -e OLLAMA_MODELS=/candidate-models -e OLLAMA_NOPRUNE=1 -e OLLAMA_NO_CLOUD=1 -e OLLAMA_NUM_PARALLEL=1 \
    -e OLLAMA_MAX_LOADED_MODELS=1 -e OLLAMA_CONTEXT_LENGTH=2048 -e OLLAMA_MAX_QUEUE=4 \
    -e LLAMA_ARG_CACHE_RAM=256 -e OLLAMA_KEEP_ALIVE=10m -p 127.0.0.1::11434 "$OLLAMA_IMAGE") || return 1
  CONTAINERS+=("$OLLAMA_ID")
  docker network connect --alias ollama "$PROJECT-private" "$OLLAMA_ID" || return 1
  GW_ID=$(docker run -d --pull=never --name "$PROJECT-gateway" \
    --label "com.docker.compose.project=$PROJECT" --label com.docker.compose.service=gateway \
    --network "$PROJECT-ingress" --cpus=0.5 --memory=512m --pids-limit=256 \
    --read-only --tmpfs /tmp:rw,size=128m --cap-drop ALL --security-opt no-new-privileges:true \
    --mount "type=bind,source=$RUNTIME/keys.json,target=/run/dsig/keys.json,readonly" \
    --mount "type=bind,source=$RUNTIME/registry.json,target=/run/dsig/models.json,readonly" \
    -e DSIG_KEYS_FILE=/run/dsig/keys.json -e MODELS_FILE=/run/dsig/models.json \
    -e "AI_MODEL=$MODEL" -e "AI_ALLOWED_MODELS=$MODEL" -e OLLAMA_URL=http://ollama:11434 \
    -e AI_NUM_THREAD=2 -e HOST_RESERVE_MIB=3072 -e AI_NUM_CTX=2048 -e RATE_MIN_INTERVAL_S=0 \
    -e INFERENCE_MAX_WAITERS=4 -e INFERENCE_MAX_WAIT_S=30 -e AI_TIMEOUT_S=90 \
    -p 127.0.0.1::8000 "$IMAGE") || return 1
  CONTAINERS+=("$GW_ID")
  docker network connect "$PROJECT-private" "$GW_ID" || return 1
  OLLAMA_PORT=$(port_of "$OLLAMA_ID" 11434/tcp) || return 1
  GW_PORT=$(port_of "$GW_ID" 8000/tcp) || return 1
  [[ "$OLLAMA_PORT" != 11434 && "$GW_PORT" != 18080 && "$GW_PORT" != 8000 ]] || { echo "Refuse default ports"; return 1; }
  OLLAMA_URL_LOCAL="http://127.0.0.1:$OLLAMA_PORT"
  GW_URL_LOCAL="http://127.0.0.1:$GW_PORT"
  for _ in {1..60}; do
    guard || return 1
    if curl --noproxy '*' -fsS --max-time 3 "$GW_URL_LOCAL/readyz" > "$OUT/ready-response.json"; then break; fi
    sleep 1
  done
  if ! curl --noproxy '*' -fsS --max-time 3 "$GW_URL_LOCAL/readyz" > "$OUT/ready-response.json"; then
    docker inspect --format '{{json .State}}' "$GW_ID" > "$OUT/gateway-state.json"
    docker logs --tail 200 "$GW_ID" > "$OUT/gateway-runtime.log" 2>&1 || true
    docker inspect --format '{{json .State}}' "$OLLAMA_ID" > "$OUT/ollama-state.json"
    docker logs --tail 200 "$OLLAMA_ID" > "$OUT/ollama-runtime.log" 2>&1 || true
    return 1
  fi
  docker inspect --format '{{.Name}} {{.Id}} {{.Image}} {{.HostConfig.NanoCpus}} {{.HostConfig.Memory}}' "$OLLAMA_ID" "$GW_ID" > "$OUT/candidate-containers.txt" || return 1
  export DSIG_BENCHMARK_KEYS
  DSIG_BENCHMARK_KEYS=$(cat "$RUNTIME/bench-keys.json")
  # Real HTTP benchmark before raw replay (cold measurement). Configuration is captured without secrets.
  printf 'model=%s\nollama_image=%s\nollama_cpu=2\nollama_memory=4g\ngw_cpu=.5\ngw_memory=512m\ncontext=2048\n' "$MODEL" "$OLLAMA_IMAGE" > "$OUT/runtime-config.txt"
  V76_CANDIDATE_STORE="$RUNTIME/model-copy" gate phase8b8_performance "$PY" scripts/phase8b_performance_gate.py --project "$PROJECT" --target "$GW_URL_LOCAL" --model "$MODEL" --confirm-demo ISOLATED_SYNTHETIC_DEMO --repeat 3 --pause 0 --out "$OUT/performance-8b8.json" || return 1
  # Raw baseline is informational: strict 100/100 is not required of an untrusted raw model.
  echo "===== raw_baseline (informational accuracy) ====="
  run "$PY" scripts/qualification/gsp_phase8b_eval.py --mode raw --confirm-isolated --ollama-url "$OLLAMA_URL_LOCAL" --model "$MODEL" --out "$OUT/gsp-raw.json" > "$OUT/raw_baseline.log" 2>&1 || true
  [[ "$GUARD_TRIPPED" == 0 ]] || return 1
  "$PY" - "$OUT/gsp-raw.json" "$OUT/model-copy.json" <<'PYRAW' || return 1
import json, sys
with open(sys.argv[1]) as f: r=json.load(f)
assert r["incident"] is None and r["summary"]["executed"] == 100 and r["summary"]["errors"] == 0
with open(sys.argv[2]) as f: model=json.load(f)
assert str(r["model_digest"]).removeprefix("sha256:") == model["manifest_sha256"]
print("Raw baseline measured:", r["summary"]["passed"], "/100")
PYRAW
  gate hybrid "$PY" scripts/qualification/gsp_phase8b_eval.py --mode hybrid --confirm-isolated --ollama-url "$OLLAMA_URL_LOCAL" --model "$MODEL" --out "$OUT/gsp-hybrid.json" || return 1
  cleanup_resources || return 1
  docker image rm "$IMAGE" >/dev/null || return 1
  IMAGE=""
  rm -rf -- "$RUNTIME"
}
# Any incomplete stage remains a failure / NOT_EXECUTED in the report. Never infer PASS from a log.
STATUS="$LIVE/gates.tsv"
printf 'gate\tstatus\n' > "$STATUS"
result=0
for item in "${STAGES[@]}"; do
  STAGE_STARTED=$SECONDS
  if [[ "$STAGE" != all && "$STAGE" != "$item" ]]; then
    printf '%s\tNOT_REQUESTED\n' "$item" >> "$STATUS"
    continue
  fi
  if [[ "$GUARD_TRIPPED" == 1 ]] || ! guard; then
    GUARD_TRIPPED=1
    printf '%s\tNOT_EXECUTED\n' "$item" >> "$STATUS"
    result=1
    break
  fi
  if [[ "$item" != static ]] && ! verify_evidence static; then
    echo "STOP: $item requires a valid static PASS with identical fingerprints"
    printf '%s\tBLOCKED\n' "$item" >> "$STATUS"; result=1; continue
  fi
  if [[ "$item" =~ ^(runtime|multimodel|gsp)$ ]] && ! verify_evidence integration; then
    echo "STOP: $item requires a valid real integration PASS"
    printf '%s\tBLOCKED\n' "$item" >> "$STATUS"; result=1; continue
  fi
  if [[ "$item" =~ ^(static|integration|historical|independent)$ ]] && verify_evidence "$item"; then
    echo "REUSED: $item (matching fingerprints and evidence)"
    printf '%s\tREUSED_PASS\n' "$item" >> "$STATUS"
    continue
  fi
  OUT="$REPORT/$item"
  if [[ -d "$OUT" ]]; then
    mkdir -p "$REPORT/attempts"
    mv "$OUT" "$(mktemp -d "$REPORT/attempts/$item-XXXXXX")/evidence"
  fi
  mkdir "$OUT"
  if ! KEY=$(fingerprint "$item" | sha256sum | cut -d' ' -f1); then
    printf '%s\tBLOCKED\n' "$item" >> "$STATUS"; result=1; continue
  fi
  printf '%s\n' "$KEY" > "$OUT/dependency-key.txt"
  if [[ "$item" == gsp && -z "${V7_GSP_PROJECT:-}" ]]; then
    printf '%s\tNOT_EXECUTED\n' "$item" >> "$STATUS"; result=1; continue
  fi
  if "${item}_stage" && guard && [[ -z "$(git status --porcelain --untracked-files=no)" ]] && cleanup_resources && [[ "$KEY" == "$(fingerprint "$item" | sha256sum | cut -d' ' -f1)" ]] && mark_pass; then
    printf '%s\tPASS\n' "$item" >> "$STATUS"
  else
    printf '%s\tFAIL\n' "$item" >> "$STATUS"; result=1
    cleanup_resources || { GUARD_TRIPPED=1; break; }
    if [[ -n "$IMAGE" ]]; then
      docker image rm "$IMAGE" >/dev/null 2>&1 || { GUARD_TRIPPED=1; break; }
      IMAGE=""
    fi
    if [[ -n "${RUNTIME:-}" && "$RUNTIME" == "$WORK"/runtime-* ]]; then rm -rf -- "$RUNTIME"; RUNTIME=""; fi
  fi
done
for item in "${STAGES[@]}"; do
  if ! awk -F '\t' -v stage="$item" '$1 == stage { found=1 } END { exit !found }' "$STATUS"; then
    printf '%s\tNOT_EXECUTED\n' "$item" >> "$STATUS"
  fi
done
printf 'historical_50_exact_replay\tNOT_EXECUTED\nenterprise_approval\tNOT_EXECUTED\n' >> "$STATUS"
cat "$STATUS"
exit "$result"
