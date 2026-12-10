#!/usr/bin/env bash
# Q05 - Sauvegarde chiffree de DSIG AI Gateway.
#
#   BACKUP_GPG_RECIPIENT=<empreinte> bash scripts/qualification/q05-backup.sh
#
# Contenu : configuration + secrets + .env + state (config.tar), base PostgreSQL
# (db.dump, inclut les donnees RAG pgvector) si le service postgres du projet
# tourne, comptages par table (db-counts.tsv), inventaire des modeles
# (models.json : noms, digests, tailles ; les poids sont retelechargeables).
# Integrite : SHA256SUMS interne + manifest.json + empreinte de l'archive.
# Chiffrement : GPG a cle PUBLIQUE (la cle privee reste hors du VPS) ou age.
# Aucune archive en clair ne quitte le repertoire de travail temporaire.
# B2 (optionnel) : B2_BUCKET[, B2_PREFIX] ; verification SHA-1 apres envoi.
# Retention locale : GFS 7/4/6 (PRUNE=1 pour appliquer).
. "$(dirname "$0")/qlib.sh"
umask 077
RELEASES_DIR="${RELEASES_DIR:-/home/ubuntu/dsig-ai-gateway-releases}"
if [[ -z "${SOURCE_DIR:-}" ]]; then
  if [[ -d "$RELEASES_DIR/current" ]]; then SOURCE_DIR="$RELEASES_DIR/current"; else SOURCE_DIR="$LIVE_DIR"; fi
fi
BACKUP_ROOT="${BACKUP_ROOT:-/home/ubuntu/dsig-ai-backups}"
WITH_DB="${WITH_DB:-auto}"
MODELS_INVENTORY="${MODELS_INVENTORY:-1}"
[[ -d "$SOURCE_DIR" ]] || qdie "SOURCE_DIR introuvable : $SOURCE_DIR"

encrypt() {  # stdin -> $1
  if [[ -n "${BACKUP_AGE_RECIPIENT:-}" ]]; then
    qneed age; age -r "$BACKUP_AGE_RECIPIENT" -o "$1"
  elif [[ -n "${BACKUP_GPG_RECIPIENT:-}" ]]; then
    qneed gpg; gpg --batch --yes --quiet --trust-model always --encrypt -r "$BACKUP_GPG_RECIPIENT" -o "$1"
  else
    qdie "aucun destinataire de chiffrement (BACKUP_GPG_RECIPIENT ou BACKUP_AGE_RECIPIENT) : sauvegarde refusee"
  fi
}
ext=gpg; [[ -n "${BACKUP_AGE_RECIPIENT:-}" ]] && ext=age
# Echec immediat si la cle publique est absente (avant tout travail).
if [[ $ext == gpg ]]; then
  [[ -n "${BACKUP_GPG_RECIPIENT:-}" ]] || qdie "BACKUP_GPG_RECIPIENT requis"
  gpg --batch --list-keys "$BACKUP_GPG_RECIPIENT" >/dev/null 2>&1 || qdie "cle publique $BACKUP_GPG_RECIPIENT absente du trousseau"
fi

t0=$(date +%s)
ts=$(qts)
mkdir -p "$BACKUP_ROOT"; chmod 700 "$BACKUP_ROOT"
stage=$(mktemp -d "$BACKUP_ROOT/.staging-$ts.XXXX")
trap 'rm -rf -- "$stage"' EXIT
notes=()

# 1. configuration et secrets
items=()
for f in compose.yaml compose.enterprise.yaml docker-compose.yml .env .release-sha secrets state app scripts; do
  [[ -e "$SOURCE_DIR/$f" ]] && items+=("$f")
done
tar -C "$SOURCE_DIR" --exclude='__pycache__' -cf "$stage/config.tar" "${items[@]}"

# 2. base PostgreSQL (V03 + RAG V06)
pg=""
if [[ "$WITH_DB" != 0 ]] && command -v docker >/dev/null; then
  pg=$(docker ps -q --filter "label=com.docker.compose.project=$AI_PROJECT" --filter label=com.docker.compose.service=postgres)
fi
if [[ -n "$pg" ]]; then
  docker exec "$pg" pg_dump -U dsig_owner -d dsig_gateway -Fc > "$stage/db.dump"
  docker exec -i "$pg" psql -At -U dsig_owner -d dsig_gateway -v ON_ERROR_STOP=1 > "$stage/db-counts.tsv" <<'SQL'
SELECT format('SELECT %L || E''\t'' || count(*) FROM %I.%I', schemaname||'.'||relname, schemaname, relname)
FROM pg_stat_user_tables ORDER BY 1 \gexec
SQL
  notes+=("db: pg_dump -Fc dsig_gateway (RAG inclus : tables pgvector)")
elif [[ "$WITH_DB" == 1 ]]; then
  qdie "WITH_DB=1 mais aucun service postgres du projet en marche"
else
  notes+=("db: aucun service postgres du projet (profil Ultra-Lite) - pas de base a sauvegarder")
fi

# 3. inventaire des modeles (lecture seule du volume, conteneur jetable sans reseau)
if [[ "$MODELS_INVENTORY" == 1 ]] && command -v docker >/dev/null \
   && docker volume inspect "${AI_PROJECT}_models" >/dev/null 2>&1; then
  img=$(docker image ls --format '{{.Repository}}:{{.Tag}}' ollama/ollama | grep -v '<none>' | head -1)
  if [[ -n "$img" ]]; then
    # shellcheck disable=SC2016  # $f est evalue dans le conteneur
    docker run --rm --network none --entrypoint sh -v "${AI_PROJECT}_models:/m:ro" "$img" -c \
      'cd /m/models/manifests && find . -type f | while read -r f; do printf "%s\t" "$f"; tr -d "\n" < "$f"; echo; done' \
      | "$PY" "$QDIR/backup_tools.py" models-inventory > "$stage/models.json"
    notes+=("modeles: inventaire seul (digests) ; poids retelechargeables via 'ollama pull'")
  fi
fi

# 4. integrite interne + manifeste (sans secret)
(cd "$stage" && find . -type f ! -name SHA256SUMS -printf '%P\n' | sort | xargs -r sha256sum > SHA256SUMS)
note_args=(); for n in "${notes[@]}"; do note_args+=(--note "$n"); done
"$PY" "$QDIR/backup_tools.py" manifest "$stage" --source "$SOURCE_DIR" \
  --source-version "$(cat "$SOURCE_DIR/.release-sha" 2>/dev/null || echo v0.1-ultralite)" \
  "${note_args[@]}" --out "$stage/manifest.json"

# 5. archive chiffree + empreinte
name="dsig-ai-$ts.tar.$ext"
tar -C "$stage" -cf - . | encrypt "$BACKUP_ROOT/$name"
(cd "$BACKUP_ROOT" && sha256sum "$name" > "$name.sha256")
cp "$stage/manifest.json" "$BACKUP_ROOT/dsig-ai-$ts.manifest.json"
size=$(stat -c %s "$BACKUP_ROOT/$name")
qlog "archive chiffree : $BACKUP_ROOT/$name ($size octets)"

# 6. Backblaze B2 (optionnel) avec verification
remote=""
if [[ -n "${B2_BUCKET:-}" ]]; then
  qneed b2
  remote="${B2_PREFIX:-dsig-ai-gateway}/$name"
  b2 file upload --no-progress "$B2_BUCKET" "$BACKUP_ROOT/$name" "$remote" >/dev/null
  b2 file upload --no-progress "$B2_BUCKET" "$BACKUP_ROOT/$name.sha256" "$remote.sha256" >/dev/null
  local_sha1=$(sha1sum "$BACKUP_ROOT/$name" | cut -d' ' -f1)
  remote_sha1=$(b2 file info "b2://$B2_BUCKET/$remote" | "$PY" -c 'import json,sys;print(json.load(sys.stdin).get("contentSha1",""))')
  [[ "$local_sha1" == "$remote_sha1" ]] || qdie "B2 : SHA-1 distant ($remote_sha1) != local ($local_sha1)"
  qlog "B2 : b2://$B2_BUCKET/$remote verifie (SHA-1)"
fi

# 7. retention locale GFS
"$PY" "$QDIR/backup_tools.py" retention "$BACKUP_ROOT" ${PRUNE:+--delete} \
  --daily "${RETENTION_DAILY:-7}" --weekly "${RETENTION_WEEKLY:-4}" --monthly "${RETENTION_MONTHLY:-6}" >&2

# 8. preuve
mkdir -p "$EVIDENCE_DIR"
"$PY" - "$EVIDENCE_DIR/backup-$ts.json" <<PY
import json, sys
sys.path.insert(0, "$QDIR")
import qlib
qlib.write_evidence(sys.argv[1], "backup", {
  "archive": "$BACKUP_ROOT/$name", "bytes": $size, "duration_s": $(( $(date +%s) - t0 )),
  "encryption": "$ext", "remote": "$remote" or None,
  "manifest": json.load(open("$BACKUP_ROOT/dsig-ai-$ts.manifest.json")),
})
PY
echo "$BACKUP_ROOT/$name"
