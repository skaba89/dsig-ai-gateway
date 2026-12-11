#!/usr/bin/env bash
# D07 against the already built Gateway image from this checkout, on Linux.
set -euo pipefail

gateway_image=${1:?Gateway image reference required}
kora_dir=${2:?Kora qualification checkout required}
root=$(git rev-parse --show-toplevel)
export D07_GATEWAY_SHA
D07_GATEWAY_SHA=$(git rev-parse HEAD)
export D07_GATEWAY_DIGEST
D07_GATEWAY_DIGEST=$(docker image inspect --format '{{.Id}}' "$gateway_image")
repository_digests=$(docker image inspect --format '{{json .RepoDigests}}' "$gateway_image")
[[ $(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$gateway_image") == linux/amd64 ]]
[[ -f "$kora_dir/apps/api/tests/d07_gateway_qualification.py" ]]
[[ -f "$kora_dir/.env.example" && ! -e "$kora_dir/.env" ]]

check_reserve() {
  local need_kib=$((3072 * 1024 + $1 * 1024))
  awk -v need="$need_kib" '/^MemAvailable:/ {print "Host MemAvailable (KiB):", $2; exit ($2 < need)}' /proc/meminfo
}

check_reserve 3072
umask 077
state=$(mktemp -d)
project="dsig-kora-d07-${GITHUB_RUN_ID:-local}-${GITHUB_RUN_ATTEMPT:-1}-$$"
network="${project}_default"
pg="${project}-gateway-db"
gateway="${project}-gateway"
compose=(docker compose --project-directory "$kora_dir" -p "$project" --profile tools)

cleanup() {
  docker stop "$gateway" "$pg" >/dev/null 2>&1 || true
  "${compose[@]}" stop postgres redis mailpit storage >/dev/null 2>&1 || true
}
trap cleanup EXIT

export D07_GATEWAY_PRODUCER_KEY D07_GATEWAY_REVIEWER_KEY
D07_GATEWAY_PRODUCER_KEY=$(openssl rand -hex 32)
D07_GATEWAY_REVIEWER_KEY=$(openssl rand -hex 32)
export POSTGRES_PASSWORD
POSTGRES_PASSWORD=$(openssl rand -hex 24)
app_password=$(openssl rand -hex 24)
python - "$state" <<'PY'
import hashlib
import json
import os
import sys
from pathlib import Path

state = Path(sys.argv[1])
credentials = []
actors = []
for identity, scopes in (
    ("producer", ["documents:write", "quality:submit", "quality:read", "quality:decide"]),
    ("reviewer", ["quality:read", "quality:decide"]),
):
    key = os.environ[f"D07_GATEWAY_{identity.upper()}_KEY"]
    credentials.append({
        "id": identity, "tenant": "d07", "app": "kora-finance",
        "sha256": hashlib.sha256(key.encode()).hexdigest(), "scopes": scopes,
    })
    actors.append({
        "tenant": "d07", "app": "kora-finance",
        "credential_id": identity, "actor": f"d07-{identity}", "approver": True,
    })
for filename, body in (("keys.json", {"version": 2, "credentials": credentials}), ("actors.json", actors)):
    path = state / filename
    path.write_text(json.dumps(body), encoding="utf-8")
    path.chmod(0o644)
PY

bash "$kora_dir/scripts/init-env.sh"
"${compose[@]}" build api-tools
check_reserve 3072
for attempt in 1 2 3; do
  "${compose[@]}" pull postgres redis mailpit storage && break
  [[ "$attempt" -eq 3 ]] && exit 1
  sleep $((attempt * 8))
done
"${compose[@]}" up -d --wait --wait-timeout 90 postgres redis mailpit storage
"${compose[@]}" run --rm --no-deps storage-init

for attempt in 1 2 3; do
  docker pull pgvector/pgvector:1.0.0-pg17 && break
  [[ "$attempt" -eq 3 ]] && exit 1
  sleep $((attempt * 8))
done
docker run -d --rm --name "$pg" --network "$network" --memory 512m \
  --tmpfs /var/lib/postgresql/data -e POSTGRES_PASSWORD -e POSTGRES_DB=gateway \
  pgvector/pgvector:1.0.0-pg17 >/dev/null
for _ in {1..30}; do
  docker exec "$pg" pg_isready -h 127.0.0.1 -U postgres -d gateway && break
  sleep 1
done
docker exec "$pg" pg_isready -h 127.0.0.1 -U postgres -d gateway >/dev/null
export MIGRATION_DATABASE_URL="postgresql+psycopg://postgres:$POSTGRES_PASSWORD@$pg/gateway"
docker run --rm --network "$network" --memory 256m -e MIGRATION_DATABASE_URL \
  "$D07_GATEWAY_DIGEST" alembic upgrade head
docker exec -i "$pg" psql -U postgres -d gateway -v ON_ERROR_STOP=1 \
  -v app_password="$app_password" <<'SQL'
ALTER ROLE dsig_app LOGIN PASSWORD :'app_password';
WITH tenant AS (
  INSERT INTO tenants (slug, name) VALUES ('d07', 'D07 synthétique') RETURNING id
)
INSERT INTO applications (tenant_id, slug, name)
  SELECT id, 'kora-finance', 'Kora de recette' FROM tenant;
SQL

export DATABASE_URL="postgresql+psycopg://dsig_app:$app_password@$pg/gateway"
docker run -d --rm --name "$gateway" --network "$network" \
  --network-alias dsig-kora-d07-gateway --memory 512m \
  --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges \
  --mount "type=bind,src=$state/keys.json,dst=/run/dsig/keys.json,readonly" \
  --mount "type=bind,src=$state/actors.json,dst=/run/dsig/actors.json,readonly" \
  -e DATABASE_URL -e QUALITY_API_ENABLED=1 -e QUALITY_ACCESS_FILE=/run/dsig/actors.json \
  -e HOST_RESERVE_MIB=3072 "$D07_GATEWAY_DIGEST" >/dev/null
for _ in {1..30}; do
  docker exec "$gateway" python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)" 2>/dev/null && break
  sleep 1
done
docker exec "$gateway" python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)"
[[ $(docker inspect --format '{{.Image}}' "$gateway") == "$D07_GATEWAY_DIGEST" ]]
printf 'D07 gateway_sha=%s image_id=%s repo_digests=%s kora_sha=%s kernel=%s\n' \
  "$D07_GATEWAY_SHA" "$D07_GATEWAY_DIGEST" "$repository_digests" \
  "$(git -C "$kora_dir" rev-parse HEAD)" "$(uname -sr)"

check_reserve 512
httpx_requirement=$(sed -n '/^httpx==/p' "$root/app/requirements.txt")
[[ "$httpx_requirement" =~ ^httpx==[0-9]+\.[0-9]+\.[0-9]+$ ]]
"${compose[@]}" run --rm --no-deps -T \
  -e D07_GATEWAY_SHA -e D07_GATEWAY_DIGEST -e D07_GATEWAY_PRODUCER_KEY -e D07_GATEWAY_REVIEWER_KEY \
  -e PYTHONPATH=/repo/apps/api/src:/gateway-sdk:/tmp/d07-sdk-deps \
  -v "$root/sdk/python:/gateway-sdk:ro" api-tools \
  sh -ec 'uv pip install --target /tmp/d07-sdk-deps "$1"
    pytest -q -rs --tb=short -o cache_dir=/tmp/dsig-pilot-pytest tests/d07_gateway_qualification.py' sh "$httpx_requirement"
check_reserve 0
