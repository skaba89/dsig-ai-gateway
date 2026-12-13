#!/usr/bin/env bash
# Initialisation idempotente. Ne regenere JAMAIS un secret existant.
. "$(dirname "$0")/lib.sh"
umask 077
mkdir -p secrets backups state
if [[ ! -f secrets/keys.json ]]; then
  python3 scripts/keys.py init
  log "secrets/keys.json cree (format v2, cles affichees une seule fois ci-dessus)"
else
  log "secrets/keys.json existant conserve"
fi
chmod 600 secrets/keys.json
if [[ ! -f .env ]]; then
  {
    echo "DSIG_UID=$(id -u)"
    echo "DSIG_GID=$(id -g)"
    # Aucun modele ici : le defaut unique vient de compose.yaml et lib.sh. L'ecrire dans
    # .env le figerait (l'installation neuve demarrait avec un modele non qualifie).
    echo "GATEWAY_PORT=18080"
  } > .env
  log ".env cree"
else
  log ".env existant conserve"
fi
. ./.env
owner=$(stat -c %u secrets/keys.json)
if [[ "$owner" != "$DSIG_UID" ]]; then
  die "secrets/keys.json appartient a l'UID $owner, la passerelle tourne en $DSIG_UID.
  Corriger sans regenerer les cles : sudo chown $DSIG_UID:$DSIG_GID secrets/keys.json"
fi
if [[ "$PROFILE" == enterprise && ! -f secrets/postgres_owner_password ]]; then
  python3 -c "import secrets;print(secrets.token_urlsafe(32))" > secrets/postgres_owner_password
  chmod 600 secrets/postgres_owner_password
  log "mot de passe PostgreSQL proprietaire genere"
fi
