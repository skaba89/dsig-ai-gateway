#!/usr/bin/env bash
# Rétention (V13), profil Enterprise. Exécuté par le propriétaire de la base,
# jamais par la passerelle. Durées : docs/RETENTION.md (minimums imposés en base).
# Usage : bash scripts/31-retention.sh                    # purge selon les durées
#         bash scripts/31-retention.sh erase <tenant-slug> # effacement d'un tenant
. "$(dirname "$0")/lib.sh"
[[ "$PROFILE" == enterprise ]] || die "PROFILE=enterprise requis"
JOBS_DAYS="${RETENTION_JOBS_DAYS:-30}"
DOCS_DAYS="${RETENTION_DOCUMENTS_DAYS:-365}"
USAGE_DAYS="${RETENTION_USAGE_DAYS:-400}"
psql_owner() { compose exec -T postgres psql -U dsig_owner -d dsig_gateway -v ON_ERROR_STOP=1 -At "$@"; }
case "${1:-purge}" in
  purge)
    log "rétention : travaux ${JOBS_DAYS} j, documents ${DOCS_DAYS} j, usage ${USAGE_DAYS} j"
    psql_owner -c "SELECT * FROM retention_purge(${JOBS_DAYS}, ${DOCS_DAYS}, ${USAGE_DAYS})" ;;
  erase)
    slug="${2:?slug du tenant}"
    [[ "$slug" =~ ^[a-z0-9][a-z0-9-]{1,62}$ ]] || die "slug invalide"
    [[ "${CONFIRM_ERASE:-}" == "$slug" ]] || die "confirmer avec CONFIRM_ERASE=$slug (irréversible ; sauvegarder d'abord)"
    psql_owner -c "SELECT * FROM tenant_purge_data('$slug')" ;;
  *) die "usage : $0 [purge | erase <slug>]" ;;
esac
