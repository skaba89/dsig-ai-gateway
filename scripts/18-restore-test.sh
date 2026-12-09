#!/usr/bin/env bash
# Test de restauration V18, dans un environnement ISOLÉ et jetable :
# conteneur PostgreSQL sans réseau (--network none), données en tmpfs. Ne
# touche jamais la production, ses volumes ni ses conteneurs.
#
# Mesure :
#   RTO = durée de la restauration jusqu'aux contrôles validés ;
#   RPO = âge de la sauvegarde restaurée au moment du test.
# Contrôles : empreintes SHA-256 du manifeste, pg_restore sans erreur,
# comptages par table identiques à ceux de la sauvegarde, version Alembic,
# chargement réel du RDB dans un Valkey isolé et extraction de la configuration.
#
# Usage : bash scripts/18-restore-test.sh backups/dsig-ai-<ts>.tar[.age]
#         (BACKUP_AGE_IDENTITY = clé privée age pour une archive chiffrée)
. "$(dirname "$0")/lib.sh"
archive="${1:?archive à restaurer}"
[[ -f "$archive" ]] || die "archive introuvable : $archive"
PG_IMAGE="${POSTGRES_IMAGE:-pgvector/pgvector:1.0.0-pg17}"
VALKEY_IMAGE="${VALKEY_IMAGE:-valkey/valkey:8.1.12-alpine}"
start=$(date +%s.%N)
tmp=$(mktemp -d)
name="dsig-restore-test-$$"
valkey_name="$name-valkey"
cleanup() { docker rm -f "$name" "$valkey_name" >/dev/null 2>&1 || true; rm -rf "$tmp"; }
trap cleanup EXIT

if [[ -f "$archive.sha256" ]]; then
  (cd "$(dirname "$archive")" && sha256sum -c "$(basename "$archive").sha256" >/dev/null) \
    || die "empreinte de l'archive invalide"
fi
if [[ "$archive" == *.age ]]; then
  need age
  [[ -n "${BACKUP_AGE_IDENTITY:-}" ]] || die "BACKUP_AGE_IDENTITY requis pour déchiffrer"
  age -d -i "$BACKUP_AGE_IDENTITY" -o "$tmp/archive.tar" "$archive"
else
  cp "$archive" "$tmp/archive.tar"
fi
dir=$(python3 - "$tmp" <<'EOF'
import hashlib
import json
import re
import sys
import tarfile
from pathlib import Path, PurePosixPath

temp = Path(sys.argv[1])
allowed = {"config.tar.gz", "db.dump", "db.counts", "valkey.rdb", "manifest.json"}
with tarfile.open(temp / "archive.tar", "r:") as archive:
    members = iter(archive)
    root = next(members, None)
    if not root or not root.isdir() or not re.fullmatch(r"dsig-ai-[0-9]{8}T[0-9]{6}Z", root.name):
        sys.exit("Racine de sauvegarde invalide")
    destination = temp / root.name
    destination.mkdir(mode=0o700)
    files = set()
    for member in members:
        filename = PurePosixPath(member.name).name
        if (not member.isfile() or member.name != f"{root.name}/{filename}"
                or filename not in allowed or filename in files):
            sys.exit("Entrée de sauvegarde inattendue")
        archive.extract(member, temp, filter="data")
        files.add(filename)

if not {"config.tar.gz", "manifest.json"} <= files:
    sys.exit("Configuration ou manifeste absent")
manifest = json.loads((destination / "manifest.json").read_text())
if manifest["files"].keys() != files - {"manifest.json"} or manifest["id"] != root.name:
    sys.exit("Manifeste incohérent")
for filename, meta in manifest["files"].items():
    with (destination / filename).open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    if digest != meta["sha256"] or (destination / filename).stat().st_size != meta["bytes"]:
        sys.exit("Empreinte invalide")

config = temp / "config-restore"
config.mkdir(mode=0o700)
with tarfile.open(destination / "config.tar.gz", "r:gz") as archive:
    archive.extractall(config, filter="data")
required = ("compose.yaml", "compose.enterprise.yaml", "app/alembic.ini", "scripts/lib.sh")
if not all((config / filename).is_file() for filename in required) or not (config / "secrets").is_dir():
    sys.exit("Configuration restaurée incomplète")
print(destination)
EOF
) || die "validation de la sauvegarde échouée"

result_db="absent"
if [[ -f "$dir/db.dump" ]]; then
  docker run -d --name "$name" --network none --tmpfs /var/lib/postgresql/data \
    -e POSTGRES_PASSWORD=restore-test-only -e POSTGRES_USER=dsig_owner -e POSTGRES_DB=dsig_gateway \
    "$PG_IMAGE" >/dev/null
  for _ in $(seq 1 60); do docker exec "$name" pg_isready -U dsig_owner -d dsig_gateway >/dev/null 2>&1 && break; sleep 1; done
  docker exec "$name" psql -U dsig_owner -d dsig_gateway -qc \
    "DO \$\$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='dsig_app') THEN CREATE ROLE dsig_app NOLOGIN; END IF; END \$\$" >/dev/null
  docker exec -i "$name" pg_restore -U dsig_owner -d dsig_gateway --exit-on-error < "$dir/db.dump"
  docker exec "$name" psql -U dsig_owner -d dsig_gateway -At -F '|' -c "
    SELECT 'alembic_version', version_num FROM alembic_version
    UNION ALL SELECT 'tenants', count(*)::text FROM tenants
    UNION ALL SELECT 'applications', count(*)::text FROM applications
    UNION ALL SELECT 'credentials', count(*)::text FROM credentials
    UNION ALL SELECT 'jobs', count(*)::text FROM jobs
    UNION ALL SELECT 'documents', count(*)::text FROM documents
    UNION ALL SELECT 'document_chunks', count(*)::text FROM document_chunks
    UNION ALL SELECT 'usage_events', count(*)::text FROM usage_events
    UNION ALL SELECT 'audit_log', count(*)::text FROM audit_log" > "$tmp/restored.counts"
  if diff -u "$dir/db.counts" "$tmp/restored.counts"; then result_db="PASS"; else result_db="FAIL"; fi
fi

result_valkey="absent"
valkey_keys=0
if [[ -s "$dir/valkey.rdb" ]]; then
  result_valkey="FAIL"
  docker run -d --name "$valkey_name" --network none --tmpfs /data \
    --mount "type=bind,source=$dir/valkey.rdb,target=/restore/dump.rdb,readonly" "$VALKEY_IMAGE" \
    sh -ec 'cp /restore/dump.rdb /data/dump.rdb; exec docker-entrypoint.sh valkey-server --dir /data --save "" --appendonly no' \
    >/dev/null
  for _ in $(seq 1 30); do
    if docker exec "$valkey_name" valkey-cli PING 2>/dev/null | grep -qx PONG; then
      if keyspace=$(docker exec "$valkey_name" valkey-cli --raw INFO keyspace) &&
          [[ "$keyspace" == "# Keyspace"* ]]; then
        valkey_keys=$(awk -F 'keys=|,' '/^db[0-9]+:/ { count += $2 } END { print count+0 }' <<<"$keyspace")
        result_valkey="PASS"
      fi
      break
    fi
    [[ "$(docker inspect -f '{{.State.Running}}' "$valkey_name")" == true ]] || break
    sleep 1
  done
fi

end=$(date +%s.%N)
mkdir -p state
out="state/restore-$(date -u +%Y%m%dT%H%M%SZ).json"
python3 - "$dir" "$start" "$end" "$result_db" "$result_valkey" "$archive" "$out" "$valkey_keys" <<'EOF'
import json, sys, time
d, start, end, db, valkey, archive, out, valkey_keys = sys.argv[1:]
m = json.load(open(d + "/manifest.json"))
verdict = "PASS" if db in ("PASS", "absent") and valkey in ("PASS", "absent") and (db == "PASS" or m["profile"] != "enterprise") else "FAIL"
rep = {"archive": archive, "backup_id": m["id"], "profile": m["profile"],
       "rto_seconds": round(float(end) - float(start), 1),
       "rpo_seconds_at_test": round(time.time() - m["created_at"], 1),
       "database": db, "valkey": valkey, "valkey_keys": int(valkey_keys), "configuration": "PASS",
       "db_counts": m.get("db_counts"), "verdict": verdict}
json.dump(rep, open(out, "w"), indent=1)
print(json.dumps(rep))
sys.exit(0 if verdict == "PASS" else 1)
EOF
