#!/usr/bin/env bash
# Sauvegarde configuration + secrets (+ base PostgreSQL en profil enterprise).
# Les poids des modeles sont retelechargeables et ne sont pas sauvegardes.
# L'archive contient des secrets : la chiffrer (age/gpg) avant tout export.
. "$(dirname "$0")/lib.sh"
umask 077
mkdir -p backups
ts=$(date -u +%Y%m%dT%H%M%SZ)
files=(compose.yaml compose.enterprise.yaml app scripts secrets)
[[ -f .env ]] && files+=(.env)
[[ -d state ]] && files+=(state)
tar -czf "backups/config-$ts.tar.gz" "${files[@]}"
sha256sum "backups/config-$ts.tar.gz" > "backups/config-$ts.tar.gz.sha256"
log "backups/config-$ts.tar.gz"
if [[ "$PROFILE" == enterprise ]]; then
  compose exec -T postgres pg_dump -U dsig_owner -d dsig_gateway -Fc > "backups/db-$ts.dump"
  sha256sum "backups/db-$ts.dump" > "backups/db-$ts.dump.sha256"
  log "backups/db-$ts.dump"
fi
