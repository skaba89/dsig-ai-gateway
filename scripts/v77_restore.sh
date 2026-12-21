#!/usr/bin/env bash
# Called only by strict integration with a freshly created candidate container ID.
set -Eeuo pipefail
umask 077
source_id=${1:?}
project=${2:?}
image=${3:?}
[[ $source_id =~ ^[a-f0-9]{64}$ && $project =~ ^v72-[a-z0-9_-]+-demo$ && $image =~ ^sha256:[a-f0-9]{64}$ ]]
[[ ${V77_STRICT:-} == 1 ]]
engine() { /usr/bin/docker --host unix:///var/run/docker.sock "$@"; }
[[ $(engine inspect --format '{{.Name}} {{.Image}}' "$source_id") == "/$project-pg $image" ]]
work=$(mktemp -d /dev/shm/v77-XXXXXXXX)
target=""
cleanup() {
  if [[ -n $target ]]; then engine rm -f -v "$target" >/dev/null; fi
  rm -f -- "$work"/{identity,archive,damaged}
  rmdir "$work"
}
trap cleanup EXIT
trap 'exit 130' INT TERM
age-keygen -o "$work/identity" 2>/dev/null
recipient=$(age-keygen -y "$work/identity")
db=dsig_phase8b_security
clock_ms() { python3 -c 'import time; print(time.monotonic_ns() // 1000000)'; }
# Use an isolated synthetic table even when the candidate already has RAG data.
checkpoint=$(clock_ms)
engine exec -i "$source_id" psql -X -U dsig_owner -d "$db" -v ON_ERROR_STOP=1 >/dev/null <<'SQL'
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE v77_marker (n integer PRIMARY KEY, embedding vector(3) NOT NULL);
INSERT INTO v77_marker VALUES (77, '[1,0,0]'), (78, '[0,1,0]');
CREATE INDEX v77_embedding_hnsw ON v77_marker USING hnsw (embedding vector_cosine_ops);
SQL
engine exec "$source_id" pg_dump -Fc -U dsig_owner "$db" | age -r "$recipient" -o "$work/archive"
digest=$(sha256sum "$work/archive" | cut -d' ' -f1)
head -c 32 "$work/archive" > "$work/damaged"
[[ $(sha256sum "$work/damaged" | cut -d' ' -f1) != "$digest" ]]
if age -d -i "$work/identity" "$work/damaged" >/dev/null 2>&1; then exit 1; fi
# Commit a write beyond the recovery point, then simulate loss of access.
engine exec "$source_id" psql -X -U dsig_owner -d "$db" -v ON_ERROR_STOP=1 \
  -c "INSERT INTO v77_marker VALUES (79, '[0,0,1]')" >/dev/null
start=$(clock_ms)
target=$(engine run -d --pull=never --network none --cpus=0.5 --memory=1g --pids-limit=256   --tmpfs /var/lib/postgresql/data:rw,size=768m,mode=0700 -e POSTGRES_USER=dsig_owner   -e "POSTGRES_PASSWORD=$(openssl rand -hex 24)" "$image")
for _ in {1..60}; do
  engine exec "$target" pg_isready -h 127.0.0.1 -U dsig_owner >/dev/null && break
  sleep 1
done
printf '%s  %s\n' "$digest" "$work/archive" | sha256sum --check --status
age -d -i "$work/identity" "$work/archive" | engine exec -i "$target" pg_restore   --exit-on-error --no-owner --no-acl -U dsig_owner -d postgres
verify_recovery() {
  local actual
  actual=$(engine exec -i "$target" psql -X -qAt -U dsig_owner -d postgres -v ON_ERROR_STOP=1 <<'SQL'
SELECT n, embedding::text FROM v77_marker ORDER BY n;
SELECT i.indisvalid AND i.indisready AND a.amname = 'hnsw'
FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid JOIN pg_am a ON a.oid = c.relam
WHERE i.indrelid = 'v77_marker'::regclass AND c.relname = 'v77_embedding_hnsw';
SET enable_seqscan = off;
SELECT n FROM v77_marker ORDER BY embedding <=> '[0,1,0]'::vector LIMIT 1;
SQL
  ) || return 1
  [[ $actual == $'77|[1,0,0]\n78|[0,1,0]\nt\n78' ]]
}
verify_recovery
finish=$(clock_ms)
printf 'restore_seconds=%s marker=PASS corruption_rejected=PASS sha256=%s\n' "$(((finish-start)/1000))" "$digest"
printf 'pgvector=PASS synthetic_recovery_ms=%s recovery_point_age_upper_ms=%s lost_probe_rows=1\n' \
  "$((finish-start))" "$((start-checkpoint))"
