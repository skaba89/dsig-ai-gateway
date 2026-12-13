#!/usr/bin/env bash
# V03 : migrations + role applicatif. Profil enterprise uniquement.
# Idempotent : alembic upgrade head ne rejoue rien ; le mot de passe de
# dsig_app est genere une seule fois puis conserve dans secrets/.
. "$(dirname "$0")/lib.sh"
[[ "$PROFILE" == enterprise ]] || die "PROFILE=enterprise requis"
umask 077
owner_pw=$(cat secrets/postgres_owner_password)
if [[ ! -f secrets/postgres_app_password ]]; then
  python3 -c "import secrets;print(secrets.token_urlsafe(32))" > secrets/postgres_app_password
fi
app_pw=$(cat secrets/postgres_app_password)
echo "postgresql+psycopg://dsig_app:${app_pw}@postgres:5432/dsig_gateway" > secrets/database_url
chmod 600 secrets/database_url secrets/postgres_app_password
mig_url_file=$(mktemp)
trap 'rm -f "$mig_url_file"' EXIT
echo "postgresql+psycopg://dsig_owner:${owner_pw}@postgres:5432/dsig_gateway" > "$mig_url_file"
for attempt in 1 2 3; do
  compose up -d postgres && break
  [[ "$attempt" -eq 3 ]] && die "postgres indisponible apres 3 essais"
  sleep $((attempt * 8))
done
for _ in $(seq 1 30); do compose exec -T postgres pg_isready -U dsig_owner -d dsig_gateway >/dev/null && break; sleep 2; done
# Migrations executees dans l'image passerelle, sur le reseau prive.
compose run --rm --no-deps -v "$mig_url_file:/run/mig_url:ro" -e MIGRATION_DATABASE_URL_FILE=/run/mig_url \
  --entrypoint alembic gateway -c /app/alembic.ini upgrade head
# Active la connexion du role applicatif (le mot de passe passe par stdin, pas par argv).
printf "ALTER ROLE dsig_app LOGIN PASSWORD '%s' CONNECTION LIMIT 20;\n" "$app_pw" \
  | compose exec -T postgres psql -v ON_ERROR_STOP=1 -q -U dsig_owner -d dsig_gateway
log "base a jour ; role dsig_app actif"
