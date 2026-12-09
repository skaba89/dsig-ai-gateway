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
# intégrité du fichier Valkey (valkey-check-aof/rdb si disponible).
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
cleanup() { docker rm -f "$name" >/dev/null 2>&1 || true; rm -rf "$tmp"; }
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
tar -xf "$tmp/archive.tar" -C "$tmp"
dir=$(find "$tmp" -mindepth 1 -maxdepth 1 -type d -name 'dsig-ai-*' | head -1)
[[ -n "$dir" ]] || die "contenu d'archive inattendu"

python3 - "$dir" <<'EOF' || die "empreintes du manifeste invalides"
import hashlib, json, os, sys
d = sys.argv[1]
m = json.load(open(os.path.join(d, "manifest.json")))
for name, meta in m["files"].items():
    h = hashlib.sha256(open(os.path.join(d, name), "rb").read()).hexdigest()
    assert h == meta["sha256"], name
EOF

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
if [[ -s "$dir/valkey.rdb" ]]; then
  if docker run --rm --network none -v "$dir/valkey.rdb:/data/dump.rdb:ro" "$VALKEY_IMAGE" \
      valkey-check-rdb /data/dump.rdb >/dev/null 2>&1; then result_valkey="PASS"; else result_valkey="FAIL"; fi
fi

end=$(date +%s.%N)
mkdir -p state
out="state/restore-$(date -u +%Y%m%dT%H%M%SZ).json"
python3 - "$dir" "$start" "$end" "$result_db" "$result_valkey" "$archive" "$out" <<'EOF'
import json, sys, time
d, start, end, db, valkey, archive, out = sys.argv[1:8]
m = json.load(open(d + "/manifest.json"))
verdict = "PASS" if db in ("PASS", "absent") and valkey in ("PASS", "absent") and (db == "PASS" or m["profile"] != "enterprise") else "FAIL"
rep = {"archive": archive, "backup_id": m["id"], "profile": m["profile"],
       "rto_seconds": round(float(end) - float(start), 1),
       "rpo_seconds_at_test": round(time.time() - m["created_at"], 1),
       "database": db, "valkey": valkey, "db_counts": m.get("db_counts"), "verdict": verdict}
json.dump(rep, open(out, "w"), indent=1)
print(json.dumps(rep))
sys.exit(0 if verdict == "PASS" else 1)
EOF
