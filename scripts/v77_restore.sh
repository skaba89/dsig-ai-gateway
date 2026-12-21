#!/usr/bin/env bash
# Called only by strict integration with a freshly created candidate container ID.
set -Eeuo pipefail
umask 077
source_id=${1:?}
project=${2:?}
image=${3:?}
[[ $source_id =~ ^[a-f0-9]{64}$ && $project =~ ^v72-[a-z0-9_-]+-demo$ && $image =~ ^sha256:[a-f0-9]{64}$ ]]
engine() { /usr/bin/docker --host unix:///var/run/docker.sock "$@"; }
[[ $(engine inspect --format '{{.Name}} {{.Image}}' "$source_id") == "/$project-pg $image" ]]
[[ ${V77_STRICT:-} == 1 ]]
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
engine exec "$source_id" psql -U dsig_owner -d "$db" -v ON_ERROR_STOP=1 -c "CREATE TABLE v77_marker AS SELECT 77 AS n" >/dev/null
engine exec "$source_id" pg_dump -Fc -U dsig_owner "$db" | age -r "$recipient" -o "$work/archive"
digest=$(sha256sum "$work/archive" | cut -d' ' -f1)
head -c 32 "$work/archive" > "$work/damaged"
[[ $(sha256sum "$work/damaged" | cut -d' ' -f1) != "$digest" ]]
if age -d -i "$work/identity" "$work/damaged" >/dev/null 2>&1; then exit 1; fi
start=$SECONDS
target=$(engine run -d --pull=never --network none --cpus=0.5 --memory=1g --pids-limit=256   --tmpfs /var/lib/postgresql/data:rw,size=768m,mode=0700 -e POSTGRES_USER=dsig_owner   -e "POSTGRES_PASSWORD=$(openssl rand -hex 24)" "$image")
for _ in {1..60}; do
  engine exec "$target" pg_isready -h 127.0.0.1 -U dsig_owner >/dev/null && break
  sleep 1
done
printf '%s  %s\n' "$digest" "$work/archive" | sha256sum --check --status
age -d -i "$work/identity" "$work/archive" | engine exec -i "$target" pg_restore   --exit-on-error --no-owner --no-acl -U dsig_owner -d postgres
[[ $(engine exec "$target" psql -U dsig_owner -d postgres -Atc 'SELECT n FROM v77_marker') == 77 ]]
printf 'restore_seconds=%s marker=PASS corruption_rejected=PASS sha256=%s\n' "$((SECONDS-start))" "$digest"
