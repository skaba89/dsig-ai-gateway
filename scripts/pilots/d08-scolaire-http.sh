#!/usr/bin/env bash
# D08 on a Linux runner with Docker, Python 3.11 and the school's backend dependencies.
set -euo pipefail

gateway_image=${1:?Gateway image reference required}
school=$(realpath "${2:?School qualification checkout required}")
export D08_GATEWAY_SHA
D08_GATEWAY_SHA=$(git rev-parse HEAD)
export D08_GATEWAY_DIGEST
D08_GATEWAY_DIGEST=$(docker image inspect --format '{{.Id}}' "$gateway_image")
repository_digests=$(docker image inspect --format '{{json .RepoDigests}}' "$gateway_image")
[[ $(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$gateway_image") == linux/amd64 ]]
[[ -f "$school/backend/tests/d08_gateway_http.py" && ! -e "$school/backend/.env" && ! -e "$school/.env" ]]

reserve() {
  local need_kib=$((3072 * 1024 + $1 * 1024))
  awk -v need="$need_kib" '/^MemAvailable:/ {print "Host MemAvailable (KiB):", $2; exit ($2 < need)}' /proc/meminfo
}

# Exit 125 is a daemon/registry failure (Docker Hub timeouts), not the program inside the container.
docker_run() {
  local attempt rc
  for attempt in 1 2 3; do
    docker run "$@" && return 0
    rc=$?
    [[ "$rc" -eq 125 ]] || return "$rc"
    sleep $((attempt * 8))
  done
  return 125
}

reserve 4096
umask 077
state=$(mktemp -d)
job="dsig-d08-${GITHUB_RUN_ID:-local}-${GITHUB_RUN_ATTEMPT:-1}-$$"
pg="$job-pg"
redis="$job-redis"
ollama="$job-ollama"
gateway="$job-gateway"
declare -a children=()
cleanup() {
  if ((${#children[@]})); then
    kill "${children[@]}" 2>/dev/null || true
  fi
  docker stop "$gateway" "$ollama" "$redis" "$pg" >/dev/null 2>&1 || true
}
trap cleanup EXIT

export POSTGRES_PASSWORD SECRET_KEY BOOTSTRAP_SECRET D08_SCHOOL_PASSWORD
POSTGRES_PASSWORD=$(openssl rand -hex 24)
SECRET_KEY=$(openssl rand -hex 32)
BOOTSTRAP_SECRET=$(openssl rand -hex 32)
D08_SCHOOL_PASSWORD=$(openssl rand -hex 24)
gateway_password=$(openssl rand -hex 24)
school_password=$(openssl rand -hex 24)
export D08_GATEWAY_SCHOOL_KEY D08_GATEWAY_OTHER_SCHOOL_KEY D08_GATEWAY_CHAT_ONLY_KEY
D08_GATEWAY_SCHOOL_KEY=$(openssl rand -hex 32)
D08_GATEWAY_OTHER_SCHOOL_KEY=$(openssl rand -hex 32)
D08_GATEWAY_CHAT_ONLY_KEY=$(openssl rand -hex 32)

python - "$state/keys.json" <<'PY'
import hashlib
import json
import os
import sys
from pathlib import Path

full = ["chat", "documents:write", "rag:read", "rag:write"]
credentials = [
    {"id": key.lower(), "tenant": tenant, "app": "gestion-scolaire-pro", "scopes": scopes,
     "sha256": hashlib.sha256(os.environ[f"D08_GATEWAY_{key}_KEY"].encode()).hexdigest()}
    for key, tenant, scopes in (
        ("SCHOOL", "school-d08", full),
        ("OTHER_SCHOOL", "other-school-d08", full),
        ("CHAT_ONLY", "school-d08", ["chat"]),
    )
]
path = Path(sys.argv[1])
path.write_text(json.dumps({"version": 2, "credentials": credentials}), encoding="utf-8")
path.chmod(0o644)
PY

docker network create "$job" >/dev/null
docker_run -d --rm --name "$pg" --network "$job" --memory 512m \
  -p 127.0.0.1::5432 --tmpfs /var/lib/postgresql/data -e POSTGRES_PASSWORD \
  -e POSTGRES_DB=schoolflow_e2e pgvector/pgvector:1.0.0-pg17 >/dev/null
docker_run -d --rm --name "$redis" --network "$job" --memory 128m \
  -p 127.0.0.1::6379 valkey/valkey:8.1.12-alpine valkey-server --save '' --appendonly no >/dev/null
for _ in {1..30}; do
  docker exec "$pg" pg_isready -h 127.0.0.1 -U postgres -d schoolflow_e2e && break
  sleep 1
done
docker exec "$pg" pg_isready -h 127.0.0.1 -U postgres -d schoolflow_e2e >/dev/null
docker exec "$pg" createdb -U postgres gateway
export MIGRATION_DATABASE_URL="postgresql+psycopg://postgres:$POSTGRES_PASSWORD@$pg/gateway"
docker_run --rm --network "$job" --memory 256m -e MIGRATION_DATABASE_URL \
  "$D08_GATEWAY_DIGEST" alembic upgrade head
docker exec -i "$pg" psql -U postgres -d gateway -v ON_ERROR_STOP=1 \
  -v app_password="$gateway_password" <<'SQL'
ALTER ROLE dsig_app LOGIN PASSWORD :'app_password';
WITH tenant AS (
  INSERT INTO tenants (slug, name)
  VALUES ('school-d08', 'D08 synthétique'), ('other-school-d08', 'D08 autre établissement')
  RETURNING id
)
INSERT INTO applications (tenant_id, slug, name)
  SELECT id, 'gestion-scolaire-pro', 'Établissement de recette' FROM tenant;
SQL

pg_port=$(docker port "$pg" 5432/tcp)
redis_port=$(docker port "$redis" 6379/tcp)
export REDIS_URL="redis://$redis_port/0"
export DEBUG=True
export DATABASE_URL="postgresql+psycopg://postgres:$POSTGRES_PASSWORD@$pg_port/schoolflow_e2e"
export DATABASE_URL_SYNC="$DATABASE_URL" DATABASE_URL_ASYNC="$DATABASE_URL"
export DATABASE_URL_MIGRATIONS="$DATABASE_URL"
(
  cd "$school/backend"
  alembic upgrade head
  python - "$state/schools.json" <<'PY'
import json
import os
import sys
from pathlib import Path

from app.core.database import SessionLocal
from app.core.security import get_password_hash
from app.models.tenant import Tenant
from app.models.user import User
from app.models.user_role import UserRole

with SessionLocal() as db:
    schools = [
        Tenant(name=f"Établissement synthétique D08 {suffix}", slug=f"school-d08-{suffix}",
               type="primary", subscription_plan="standard", subscription_status="active")
        for suffix in ("a", "b")
    ]
    db.add_all(schools)
    db.flush()
    password_hash = get_password_hash(os.environ["D08_SCHOOL_PASSWORD"])
    for name, role in (("admin", "TENANT_ADMIN"), ("staff", "STAFF")):
        user = User(email=f"d08-{name}@example.test", username=f"d08-{name}",
                    password_hash=password_hash, tenant_id=schools[0].id, is_verified=True)
        db.add(user)
        db.flush()
        db.add(UserRole(user_id=user.id, tenant_id=schools[0].id, role=role))
    result = {"tenant": str(schools[0].id), "other_tenant": str(schools[1].id)}
    db.commit()
Path(sys.argv[1]).write_text(json.dumps(result), encoding="utf-8")
PY
)
docker exec -i "$pg" psql -U postgres -d schoolflow_e2e -v ON_ERROR_STOP=1 \
  < "$school/scripts/ci/e2e_app_role.sql"
docker exec -i "$pg" psql -U postgres -d schoolflow_e2e -v ON_ERROR_STOP=1 \
  -v app_password="$school_password" <<'SQL'
ALTER ROLE e2e_app PASSWORD :'app_password';
SQL

reserve 4096
docker_run -d --rm --name "$ollama" --network "$job" --memory 4g --memory-swap 4g \
  -e OLLAMA_NO_CLOUD=1 -e OLLAMA_MAX_LOADED_MODELS=1 -e OLLAMA_NUM_PARALLEL=1 \
  -e LLAMA_ARG_CACHE_RAM=256 -e OLLAMA_CONTEXT_LENGTH=2048 ollama/ollama:0.40.21 >/dev/null
for _ in {1..30}; do
  docker exec "$ollama" ollama list >/dev/null 2>&1 && break
  sleep 1
done
docker exec "$ollama" ollama pull bge-m3
docker exec "$ollama" ollama pull qwen3:4b-q4_K_M
docker exec "$ollama" ollama list

export DATABASE_URL="postgresql+psycopg://dsig_app:$gateway_password@$pg/gateway"
docker_run -d --rm --name "$gateway" --network "$job" --memory 512m -p 127.0.0.1::8000 \
  --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges \
  --mount "type=bind,src=$state/keys.json,dst=/run/dsig/keys.json,readonly" \
  -e DATABASE_URL -e "OLLAMA_URL=http://$ollama:11434" -e HOST_RESERVE_MIB=3072 \
  -e EMBED_MODEL=bge-m3 -e SEQUENTIAL_MODELS=1 "$D08_GATEWAY_DIGEST" >/dev/null
export D08_GATEWAY_URL="http://$(docker port "$gateway" 8000/tcp)"
for _ in {1..30}; do
  curl -sf "$D08_GATEWAY_URL/healthz" >/dev/null && break
  sleep 1
done
curl -sf "$D08_GATEWAY_URL/healthz" >/dev/null
[[ $(docker inspect --format '{{.Image}}' "$gateway") == "$D08_GATEWAY_DIGEST" ]]

reserve 768
export DATABASE_URL="postgresql+psycopg://e2e_app:$school_password@$pg_port/schoolflow_e2e"
export DATABASE_URL_SYNC="$DATABASE_URL" DATABASE_URL_ASYNC="$DATABASE_URL"
unset DATABASE_URL_MIGRATIONS
export AI_PROVIDER_MODE=dsig_only DSIG_AI_SYNTHETIC_DATA=1
export DSIG_AI_GATEWAY_KEY="$D08_GATEWAY_CHAT_ONLY_KEY" DSIG_AI_TIMEOUT_SECONDS=120
# Non-credential marker for the local egress probe. It is generated per run.
probe_marker=$(openssl rand -hex 16)
export GROQ_API_KEY="$probe_marker" OPENROUTER_API_KEY="$probe_marker"
export GEMINI_API_KEY="$probe_marker" GLM_API_KEY="$probe_marker"
export D08_SCHOOL_URL=http://127.0.0.1:18381 D08_SCHOOL_OFFLINE_URL=http://127.0.0.1:18382
export HTTP_PROXY=http://127.0.0.1:18383 HTTPS_PROXY=http://127.0.0.1:18383 NO_PROXY=127.0.0.1
mkdir "$state/empty"
python -m http.server 18383 --bind 127.0.0.1 --directory "$state/empty" > "$state/egress.log" 2>&1 &
children+=("$!")

cd "$school/backend"
DSIG_AI_GATEWAY_URL="$D08_GATEWAY_URL" uvicorn app.main:app --host 127.0.0.1 --port 18381 \
  > "$state/online.log" 2>&1 &
children+=("$!")
DSIG_AI_GATEWAY_URL=http://127.0.0.1:1 uvicorn app.main:app --host 127.0.0.1 --port 18382 \
  > "$state/offline.log" 2>&1 &
children+=("$!")
for url in "$D08_SCHOOL_URL" "$D08_SCHOOL_OFFLINE_URL"; do
  for _ in {1..60}; do
    curl -sf "$url/health/ready" >/dev/null && break
    sleep 1
  done
  curl -sf "$url/health/ready" >/dev/null
done

python - "$state/tokens.json" <<'PY'
import json
import os
import sys
from pathlib import Path

import httpx

tokens = {}
with httpx.Client(base_url=os.environ["D08_SCHOOL_URL"], trust_env=False) as api:
    for user in ("admin", "staff"):
        response = api.post("/api/v1/auth/login/", data={
            "username": f"d08-{user}@example.test", "password": os.environ["D08_SCHOOL_PASSWORD"],
        })
        if response.status_code != 200:
            raise SystemExit(f"Échec authentification D08 {user}: HTTP {response.status_code}")
        tokens[user] = response.json()["access_token"]
Path(sys.argv[1]).write_text(json.dumps(tokens), encoding="utf-8")
PY
export D08_SCHOOL_ADMIN_TOKEN D08_SCHOOL_STAFF_TOKEN D08_SCHOOL_TENANT_ID D08_SCHOOL_OTHER_TENANT_ID
D08_SCHOOL_ADMIN_TOKEN=$(jq -er .admin "$state/tokens.json")
D08_SCHOOL_STAFF_TOKEN=$(jq -er .staff "$state/tokens.json")
D08_SCHOOL_TENANT_ID=$(jq -er .tenant "$state/schools.json")
D08_SCHOOL_OTHER_TENANT_ID=$(jq -er .other_tenant "$state/schools.json")
printf 'D08 gateway_sha=%s image_id=%s repo_digests=%s scolaire_sha=%s kernel=%s\n' \
  "$D08_GATEWAY_SHA" "$D08_GATEWAY_DIGEST" "$repository_digests" \
  "$(git -C "$school" rev-parse HEAD)" "$(uname -sr)"

test_status=0
DSIG_AI_GATEWAY_URL="$D08_GATEWAY_URL" python -m pytest -q -rs \
  tests/d08_gateway_http.py || test_status=$?
AI_PROVIDER_MODE=external GROQ_API_KEY= OPENROUTER_API_KEY= GEMINI_API_KEY= GLM_API_KEY= \
  python -m pytest -q -rs tests/test_dsig_gateway_provider.py || test_status=$?
[[ ! -s "$state/egress.log" ]] || { echo "Une tentative d'appel par proxy a été détectée."; exit 1; }
reserve 0
exit "$test_status"
