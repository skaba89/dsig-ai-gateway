#!/usr/bin/env bash
# Sauvegarde V18 : configuration + secrets, base PostgreSQL et Valkey (profil
# enterprise), manifeste avec empreintes SHA-256 et comptages, chiffrement age
# (clé PUBLIQUE sur le serveur, clé privée hors ligne), copie distante
# optionnelle (rclone, compatible Backblaze B2), rotation locale.
#
# Ne touche jamais un volume : les données sont lues via pg_dump / valkey-cli.
# Les poids des modèles sont retéléchargeables et ne sont pas sauvegardés.
#
# Variables :
#   BACKUP_AGE_RECIPIENTS  fichier de clés publiques age (OBLIGATOIRE pour un export distant)
#   BACKUP_REMOTE          destination rclone, ex. "b2dsig:dsig-ai-backups" (optionnel)
#   BACKUP_KEEP            nombre de sauvegardes locales conservées (défaut 7)
. "$(dirname "$0")/lib.sh"
umask 077
mkdir -p backups
ts=$(date -u +%Y%m%dT%H%M%SZ)
id="dsig-ai-$ts"
work="backups/$id"
mkdir -p "$work"
trap 'rm -rf "$work"' EXIT

files=(compose.yaml compose.enterprise.yaml app scripts secrets)
[[ -f .env ]] && files+=(.env)
[[ -d config ]] && files+=(config)
tar --exclude='__pycache__' -czf "$work/config.tar.gz" "${files[@]}"

if [[ "$PROFILE" == enterprise ]]; then
  compose exec -T postgres pg_dump -U dsig_owner -d dsig_gateway -Fc > "$work/db.dump"
  # Comptages au moment de la sauvegarde : comparés après restauration.
  compose exec -T postgres psql -U dsig_owner -d dsig_gateway -At -F '|' -c "
    SELECT 'alembic_version', version_num FROM alembic_version
    UNION ALL SELECT 'tenants', count(*)::text FROM tenants
    UNION ALL SELECT 'applications', count(*)::text FROM applications
    UNION ALL SELECT 'credentials', count(*)::text FROM credentials
    UNION ALL SELECT 'jobs', count(*)::text FROM jobs
    UNION ALL SELECT 'documents', count(*)::text FROM documents
    UNION ALL SELECT 'document_chunks', count(*)::text FROM document_chunks
    UNION ALL SELECT 'usage_events', count(*)::text FROM usage_events
    UNION ALL SELECT 'audit_log', count(*)::text FROM audit_log" > "$work/db.counts"
  if compose ps --status running --services | grep -qx valkey; then
    compose exec -T valkey sh -c 'valkey-cli --rdb /tmp/backup.rdb >/dev/null && cat /tmp/backup.rdb && rm -f /tmp/backup.rdb' \
      > "$work/valkey.rdb"
  fi
fi

python3 - "$work" "$id" "$PROFILE" <<'EOF'
import hashlib, json, os, subprocess, sys, time
work, bid, profile = sys.argv[1:4]
files = {}
for name in sorted(os.listdir(work)):
    p = os.path.join(work, name)
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    files[name] = {"sha256": h.hexdigest(), "bytes": os.path.getsize(p)}
counts = {}
cp = os.path.join(work, "db.counts")
if os.path.exists(cp):
    for line in open(cp):
        k, _, v = line.strip().partition("|")
        if k:
            counts[k] = v
try:
    commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip() or None
except OSError:
    commit = None
json.dump({"id": bid, "created_at": time.time(), "profile": profile, "git_commit": commit,
           "files": files, "db_counts": counts}, open(os.path.join(work, "manifest.json"), "w"), indent=1)
EOF

archive="backups/$id.tar"
tar -cf "$archive" -C backups "$id"
if [[ -n "${BACKUP_AGE_RECIPIENTS:-}" ]]; then
  need age
  age -R "$BACKUP_AGE_RECIPIENTS" -o "$archive.age" "$archive"
  rm -f "$archive"
  archive="$archive.age"
else
  log "ATTENTION : archive NON chiffrée (BACKUP_AGE_RECIPIENTS absent) : contient des secrets, ne jamais l'exporter"
fi
# Nom nu (sans répertoire) : vérifiable avec `sha256sum -c` depuis le dossier de
# l'archive, localement comme après téléchargement depuis le stockage distant.
(cd "$(dirname "$archive")" && sha256sum "$(basename "$archive")") > "$archive.sha256"
log "sauvegarde $archive ($(du -h "$archive" | cut -f1))"

if [[ -n "${BACKUP_REMOTE:-}" ]]; then
  [[ "$archive" == *.age ]] || die "export distant refusé : archive non chiffrée"
  need rclone
  rclone copy --immutable "$archive" "$BACKUP_REMOTE/" && rclone copy --immutable "$archive.sha256" "$BACKUP_REMOTE/"
  rclone check --one-way --download "$(dirname "$archive")" "$BACKUP_REMOTE/" --include "$(basename "$archive")" \
    || die "vérification distante échouée"
  log "copie distante vérifiée : $BACKUP_REMOTE/$(basename "$archive")"
fi

# Rotation : ne supprime QUE des archives de ce script, dans backups/.
keep="${BACKUP_KEEP:-7}"
mapfile -t old < <(ls -1t backups/dsig-ai-*.tar backups/dsig-ai-*.tar.age 2>/dev/null | tail -n +"$((keep + 1))")
for f in "${old[@]}"; do rm -f -- "$f" "$f.sha256"; log "rotation : $f supprimée"; done
echo "$archive"
