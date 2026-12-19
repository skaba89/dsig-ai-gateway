#!/usr/bin/env bash
# CANDIDAT NON QUALIFIÉ : exclusivement projet isolé *-demo, données synthétiques.
# Plan par défaut ; apply/rollback requièrent confirmation opérateur spécifique.
set -Eeuo pipefail
umask 077
if [[ $# -lt 9 ]]; then
  echo 'Usage: plan|apply|rollback contabo|ovh hostname projet-demo service image-ou-snapshot state-dir env-demo compose-demo [override...]' >&2
  exit 2
fi
mode=$1; role=$2; host=$3; project=$4; service=$5; image=$6; state=$7; envfile=$8; shift 8
[[ $mode =~ ^(plan|apply|rollback)$ ]] || exit 2
[[ $project =~ ^[a-z0-9][a-z0-9_-]*-demo$ ]] || { echo 'Projet non DEMO : refus' >&2; exit 2; }
[[ $(hostname -s) == "$host" ]] || { echo 'Hôte différent : refus' >&2; exit 2; }
if [[ $role == contabo ]]; then
  [[ $service == gateway ]] || exit 2
elif [[ $role == ovh ]]; then
  [[ $service =~ ^(api|backend|frontend|web)$ ]] || exit 2
else
  exit 2
fi
# Auditer le compose et ses ports, sans exposer la configuration ni les secrets.
bash "$(dirname "$0")/performance_engine_demo_preflight.sh" "$role" "$host" "$project" "$envfile" "$@"
args=(docker compose --env-file "$envfile" -p "$project")
for file in "$@"; do args+=(-f "$file"); done
mapfile -t ids < <("${args[@]}" ps -q "$service")
[[ ${#ids[@]} == 1 && -n ${ids[0]} ]] || { echo 'Un service DEMO existant et unique est requis' >&2; exit 2; }
actual=$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' "${ids[0]}")
[[ $actual == "$project" ]] || exit 2
previous=$(docker inspect --format '{{.Image}}' "${ids[0]}")
[[ $previous =~ ^sha256:[a-f0-9]{64}$ ]] || exit 2
if [[ $mode == rollback ]]; then
  # Snapshot local, sans sourcing ou exécution de son contenu.
  [[ -f $image && ! -L $image ]] || exit 2
  mapfile -t snapshot < "$image"
  [[ ${#snapshot[@]} == 5 && ${snapshot[0]} == "$host" && ${snapshot[1]} == "$project" && ${snapshot[2]} == "$service" && ${snapshot[3]} == "$role" ]] || exit 2
  candidate=${snapshot[4]}
else
  # Une référence à digest ou ID exact est obligatoire (pas de tag mutable).
  [[ $image =~ ^sha256:[a-f0-9]{64}$ || $image =~ ^[a-zA-Z0-9._:/-]+@sha256:[a-f0-9]{64}$ ]] || exit 2
  candidate=$(docker image inspect --format '{{.Id}}' "$image")
fi
[[ $candidate =~ ^sha256:[a-f0-9]{64}$ ]] || exit 2
docker image inspect "$candidate" >/dev/null
printf 'Hôte=%s projet=%s service=%s mode=%s\nActuelle=%s candidate=%s\n' "$host" "$project" "$service" "$mode" "$previous" "$candidate"
[[ $mode != plan ]] || { echo 'Plan uniquement : aucun changement'; exit 0; }
[[ ${DSIG_CONFIRM_DEMO_RELEASE:-} == I_CONFIRM_SYNTHETIC_DEMO ]] || { echo 'Confirmation DEMO synthétique obligatoire : refus' >&2; exit 2; }
# umask 077 is set above: all newly created directories are private.
mkdir -p "$state"
[[ -d $state && ! -L $state ]] || exit 2
stamp=$(date -u +%Y%m%dT%H%M%SZ)
# Tag local immuable référencé par ID exact ; aucune suppression et aucun pull.
localtag="dsig-perf-candidate:${project}-${service}-${stamp}-$$"
docker tag "$candidate" "$localtag"
snap=$(mktemp "$state/${project}-${service}-rollback.XXXXXX")
printf '%s\n' "$host" "$project" "$service" "$role" "$previous" > "$snap"
override=$(mktemp "$state/${project}-${service}-image.XXXXXX.yaml")
printf 'services:\n  %s:\n    image: "%s"\n' "$service" "$localtag" > "$override"
printf 'Snapshot rollback: %s\nOverride appliqué: %s\n' "$snap" "$override"
"${args[@]}" -f "$override" up -d --no-deps --no-build --pull never "$service"
"${args[@]}" -f "$override" ps "$service"
echo 'Recette non qualifiée : vérifier readiness, tunnel, SSE, JSON, quotas, puis décider. Ne pas déployer en production.'
