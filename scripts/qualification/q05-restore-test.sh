#!/usr/bin/env bash
# Q05 - Test de restauration ISOLE et chronometre (RTO/RPO mesures).
#
#   bash scripts/qualification/q05-restore-test.sh <archive.tar.gpg|b2://bucket/cle>
#
# 1. telecharge (B2) ou lit l'archive, verifie son empreinte SHA-256 ;
# 2. dechiffre dans un repertoire temporaire 0700 (cle privee requise : a faire
#    sur une machine de restauration, ou sur le VPS avec une cle de test) ;
# 3. verifie SHA256SUMS et le manifeste ;
# 4. valide la configuration restauree (docker compose config, projet isole) ;
# 5. restaure db.dump dans un PostgreSQL JETABLE : --network none, donnees en
#    tmpfs, --rm (aucun volume cree), puis compare les comptages par table ;
# 6. ecrit restore-<ts>.json : RTO mesure, age de la sauvegarde (RPO), controles.
# Rien n'est restaure sur l'installation en service.
. "$(dirname "$0")/qlib.sh"
umask 077
src="${1:?archive ou b2://bucket/cle}"
started=$(qts)
work=$(mktemp -d "${TMPDIR:-/tmp}/dsig-ai-restore-$started.XXXX")
pgname="dsig-ai-restoretest-$started"
cleanup() {
  docker rm -f "$pgname" >/dev/null 2>&1 || true   # conteneur jetable de ce test uniquement
  rm -rf -- "$work"
}
trap cleanup EXIT
declare -A chk=()

if [[ "$src" == b2://* ]]; then
  qneed b2
  b2 file download --no-progress "$src" "$work/archive" >/dev/null
  b2 file download --no-progress "$src.sha256" "$work/archive.sha256" >/dev/null
  arch="$work/archive"; expected=$(cut -d' ' -f1 "$work/archive.sha256")
else
  arch="$src"; expected=$(cut -d' ' -f1 "$src.sha256" 2>/dev/null || true)
fi
[[ -n "$expected" ]] || qdie "empreinte .sha256 introuvable pour $src"
if [[ "$(sha256sum "$arch" | cut -d' ' -f1)" == "$expected" ]]; then chk[archive_sha256]=true
else chk[archive_sha256]=false; qdie "empreinte de l'archive invalide (alteration ?)"; fi

mkdir -p "$work/x"
case "$arch" in
  *.age) qneed age; age -d -i "${AGE_IDENTITY:?AGE_IDENTITY requis}" "$arch" | tar -C "$work/x" -xf - ;;
  *) gpg --batch --quiet --decrypt "$arch" | tar -C "$work/x" -xf - ;;
esac
chk[decrypt]=true
if (cd "$work/x" && sha256sum --quiet -c SHA256SUMS); then chk[internal_sha256]=true
else chk[internal_sha256]=false; fi

mkdir -p "$work/config"
tar -C "$work/config" -xf "$work/x/config.tar"
[[ -f "$work/config/compose.yaml" ]] && chk[config_present]=true || chk[config_present]=false
if [[ -f "$work/config/secrets/keys.json" ]] && [[ "$(stat -c %a "$work/config/secrets/keys.json")" == 600 ]]; then
  chk[secrets_0600]=true; else chk[secrets_0600]=false; fi
if command -v docker >/dev/null && [[ "${SKIP_DOCKER:-0}" != 1 ]]; then
  files=(-f compose.yaml); [[ -f "$work/config/compose.enterprise.yaml" && -f "$work/config/secrets/postgres_owner_password" ]] \
    && files+=(-f compose.enterprise.yaml)
  if (cd "$work/config" && docker compose -p "dsig-ai-restoretest-$started" "${files[@]}" config -q 2>/dev/null); then
    chk[compose_valid]=true; else chk[compose_valid]=false; fi
fi

if [[ -f "$work/x/db.dump" ]]; then
  qneed docker
  pw=$("$PY" -c 'import secrets;print(secrets.token_urlsafe(24))')
  docker run -d --rm --name "$pgname" --network none --tmpfs /var/lib/postgresql/data:rw,size=4g \
    --memory 768m --cpus 1 --label dsig.qualification=restore-test \
    -e POSTGRES_PASSWORD="$pw" -e POSTGRES_USER=dsig_owner -e POSTGRES_DB=dsig_gateway \
    "${RESTORE_PG_IMAGE:-pgvector/pgvector:1.0.0-pg17}" >/dev/null
  for _ in $(seq 1 60); do docker exec "$pgname" pg_isready -U dsig_owner -d dsig_gateway >/dev/null 2>&1 && break; sleep 1; done
  docker exec -i "$pgname" pg_restore -U dsig_owner -d dsig_gateway --no-owner --exit-on-error < "$work/x/db.dump" \
    && chk[db_restore]=true || chk[db_restore]=false
  if [[ -f "$work/x/db-counts.tsv" ]]; then
    docker exec -i "$pgname" psql -At -U dsig_owner -d dsig_gateway > "$work/counts-after.tsv" <<'SQL'
SELECT format('SELECT %L || E''\t'' || count(*) FROM %I.%I', schemaname||'.'||relname, schemaname, relname)
FROM pg_stat_user_tables ORDER BY 1 \gexec
SQL
    if diff <(sort "$work/x/db-counts.tsv") <(sort "$work/counts-after.tsv") >/dev/null; then
      chk[db_row_counts]=true; else chk[db_row_counts]=false; fi
  fi
fi
[[ -f "$work/x/models.json" ]] && chk[models_inventory]=true

checks="$work/checks.json"
{ printf '{'; sep=""; for k in "${!chk[@]}"; do printf '%s"%s": %s' "$sep" "$k" "${chk[$k]}"; sep=", "; done; echo '}'; } > "$checks"
mkdir -p "$EVIDENCE_DIR"
rc=0
"$PY" "$QDIR/backup_tools.py" restore-report --manifest "$work/x/manifest.json" --started "$started" \
  --checks "$checks" --out "$EVIDENCE_DIR/restore-$started.json" || rc=$?
exit $rc
