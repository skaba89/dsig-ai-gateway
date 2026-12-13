#!/usr/bin/env bash
# Q04 - Migration Ultra-Lite V0.1 (installe, hors git) -> version GitHub.
#
#   q04-migrate.sh plan                  # LECTURE SEULE (defaut) : inventaire + budget + ecarts
#   CONFIRM=oui q04-migrate.sh apply     # sauvegarde, release, bascule, verification, rollback auto
#   q04-migrate.sh verify                # controles post-migration
#   CONFIRM=oui q04-migrate.sh rollback  # retour a l'installation V0.1 (q04-rollback.sh)
#
# Variables : TARGET_REF (defaut origin/main), PROFILE (ultra-lite|enterprise),
#   LIVE_DIR (/home/ubuntu/dsig-ai-gateway), RELEASES_DIR, OLLAMA_MEM_LIMIT (4g).
#
# Preserve : volume dsig-ai-gateway_models (modeles), secrets (copies 0600,
# jamais regeneres), configuration (repertoire V0.1 intact), reseaux du projet,
# applications DSIG (aucune action hors projet dsig-ai-gateway).
# Idempotent : chaque etape est consignee dans $RELEASES_DIR/migration.state.
. "$(dirname "$0")/qlib.sh"
qneed docker; qneed git; qneed curl
cmd="${1:-plan}"
TARGET_REF="${TARGET_REF:-origin/main}"
PROFILE="${PROFILE:-ultra-lite}"
RELEASES_DIR="${RELEASES_DIR:-/home/ubuntu/dsig-ai-gateway-releases}"
BACKUP_ROOT="${BACKUP_ROOT:-/home/ubuntu/dsig-ai-backups}"
OLLAMA_MEM_LIMIT="${OLLAMA_MEM_LIMIT:-4g}"
STATE="$RELEASES_DIR/migration.state"
MODELS_VOLUME="${AI_PROJECT}_models"
export PROFILE

step_done() { [[ -f "$STATE" ]] && grep -qx "$1" "$STATE"; }
mark()      { mkdir -p "$RELEASES_DIR"; echo "$1" >> "$STATE"; }
state_get() { [[ -f "$STATE" ]] && sed -n "s/^$1=//p" "$STATE" | tail -1; }
to_mib()    { local v="${1,,}"; case "$v" in *g) echo $(( ${v%g} * 1024 ));; *m) echo "${v%m}";; *) echo $(( v / 1048576 ));; esac; }

compose_files() {
  local d="$1"; local f=(-f "$d/compose.yaml")
  [[ "$PROFILE" == enterprise ]] && f+=(-f "$d/compose.enterprise.yaml")
  printf '%s\n' "${f[@]}"
}

inventory() {
  echo "== Installation en service : $LIVE_DIR"
  [[ -d "$LIVE_DIR" ]] || qdie "$LIVE_DIR absent"
  [[ -d "$LIVE_DIR/.git" ]] && echo "  depot git : oui" || echo "  depot git : NON (copie manuelle V0.1)"
  for f in compose.yaml docker-compose.yml .env secrets/keys.json; do
    [[ -e "$LIVE_DIR/$f" ]] && echo "  present : $f ($(stat -c '%U %a' "$LIVE_DIR/$f"))"
  done
  echo "== Ambiguite compose"
  if [[ -f "$LIVE_DIR/compose.yaml" && -f "$LIVE_DIR/docker-compose.yml" ]]; then
    echo "  compose.yaml ET docker-compose.yml presents : Docker Compose choisit compose.yaml"
  fi
  local used; used=$(docker ps -a --filter "label=com.docker.compose.project=$AI_PROJECT" \
    --format '{{.Label "com.docker.compose.project.config_files"}}' | sort -u)
  echo "  fichier(s) reellement utilise(s) par les conteneurs : ${used:-aucun conteneur}"
  if [[ -f "$LIVE_DIR/docker-compose.yml" ]]; then
    local vols; vols=$(awk '/^volumes:/{v=1;next} v&&/^  [a-z_]+:/{gsub(/[: ]/,"");print}' "$LIVE_DIR/docker-compose.yml")
    for v in $vols; do
      docker volume inspect "${AI_PROJECT}_$v" >/dev/null 2>&1 \
        && echo "  docker-compose.yml : volume ${AI_PROJECT}_$v existe" \
        || echo "  docker-compose.yml : volume ${AI_PROJECT}_$v ABSENT -> ce fichier n'a jamais servi ; le lancer ouvrirait un Ollama VIDE"
    done
  fi
  echo "== Modeles (volume $MODELS_VOLUME)"
  docker volume inspect "$MODELS_VOLUME" >/dev/null 2>&1 || qdie "volume $MODELS_VOLUME introuvable"
  echo "  volume present (conserve tel quel : meme nom de projet, meme volume)"
  echo "== Conteneurs IA"
  docker ps -a --filter "label=com.docker.compose.project=$AI_PROJECT" --format '  {{.Names}} {{.Image}} {{.Status}}'
}

budget() {
  # Somme des limites memoire du profil cible contre la RAM reellement disponible.
  local avail ai_now=0 limits=0 id
  avail=$(mem_available_mib)
  while read -r id; do
    [[ -n "$id" ]] && ai_now=$(( ai_now + $(docker stats --no-stream --format '{{.MemUsage}}' "$id" \
      | awk '{v=$1; if (v~/GiB/){sub("GiB","",v); v*=1024} else if (v~/MiB/){sub("MiB","",v)} else {v=0}; printf "%d", v}') ))
  done < <(docker ps -q --filter "label=com.docker.compose.project=$AI_PROJECT")
  limits=$(( $(to_mib "$OLLAMA_MEM_LIMIT") + 512 ))
  [[ "$PROFILE" == enterprise ]] && limits=$(( limits + 768 + 256 + 1024 ))
  local free_after=$(( avail + ai_now - limits ))
  echo "== Budget memoire (profil $PROFILE)"
  echo "  disponible=${avail} Mio, IA actuelle=${ai_now} Mio, limites cibles=${limits} Mio, reserve=${RESERVE_MIB} Mio"
  echo "  pire cas apres migration : ${free_after} Mio disponibles"
  if (( free_after < RESERVE_MIB )); then
    echo "  BUDGET : NO-GO (reserve de ${RESERVE_MIB} Mio non garantie si tous les services atteignent leur limite)"
    return 1
  fi
  echo "  BUDGET : GO"
}

prepare_release() {
  local sha; sha=$(git -C "$REPO" rev-parse --short=12 "$TARGET_REF")
  local rel="$RELEASES_DIR/$sha"
  mkdir -p "$RELEASES_DIR"; chmod 700 "$RELEASES_DIR"
  if [[ ! -f "$rel/.release-sha" ]]; then
    qlog "extraction de $TARGET_REF ($sha) vers $rel"
    mkdir -p "$rel.tmp"
    git -C "$REPO" archive "$sha" | tar -x -C "$rel.tmp"
    echo "$sha" > "$rel.tmp/.release-sha"
    mv "$rel.tmp" "$rel"
  fi
  # Secrets : copie preservant 0600 et proprietaire ; jamais d'ecrasement.
  mkdir -p "$rel/secrets"; chmod 700 "$rel/secrets"
  local f
  for f in "$LIVE_DIR"/secrets/*; do
    [[ -e "$rel/secrets/$(basename "$f")" ]] || cp -p "$f" "$rel/secrets/"
  done
  if [[ ! -f "$rel/.env" ]]; then
    umask 077
    {
      echo "DSIG_UID=$(stat -c %u "$rel/secrets/keys.json")"
      echo "DSIG_GID=$(stat -c %g "$rel/secrets/keys.json")"
      echo "AI_MODEL=${AI_MODEL:-qwen3:0.6b}"
      echo "AI_ALLOWED_MODELS=${AI_ALLOWED_MODELS:-qwen3:0.6b}"
      echo "GATEWAY_PORT=18080"
      echo "GATEWAY_TAG=$sha"
      echo "OLLAMA_MEM_LIMIT=$OLLAMA_MEM_LIMIT"
      echo "OLLAMA_KEEP_ALIVE=${OLLAMA_KEEP_ALIVE:-5m}"
    } > "$rel/.env"
  fi
  echo "$rel"
}

cmd_plan() {
  inventory
  local rc=0; budget || rc=1
  echo "== Cible : $TARGET_REF ($(git -C "$REPO" rev-parse --short=12 "$TARGET_REF"))"
  local tmp; tmp=$(mktemp -d); trap 'rm -rf "$tmp"' RETURN
  git -C "$REPO" archive "$TARGET_REF" compose.yaml compose.enterprise.yaml | tar -x -C "$tmp"
  mkdir -p "$tmp/secrets"; : > "$tmp/secrets/postgres_owner_password"
  mapfile -t files < <(compose_files "$tmp")
  if (cd "$tmp" && docker compose -p "$AI_PROJECT" "${files[@]}" config -q); then echo "  compose cible : valide"
  else echo "  compose cible : INVALIDE"; rc=1; fi
  echo "  image Ollama cible : $(cd "$tmp" && docker compose -p "$AI_PROJECT" "${files[@]}" config --images | grep -i ollama)"
  echo "== Ecarts V0.1 -> cible (compose.yaml)"
  diff <(sed 's/#.*//;/^\s*$/d' "$LIVE_DIR/compose.yaml") <(sed 's/#.*//;/^\s*$/d' "$tmp/compose.yaml") | sed 's/^/  /' || true
  echo "== Etat de migration : $( [[ -f "$STATE" ]] && tr '\n' ' ' < "$STATE" || echo 'jamais lancee')"
  return $rc
}

cmd_apply() {
  [[ "$(state_get "done")" == "$(git -C "$REPO" rev-parse --short=12 "$TARGET_REF")" ]] && { qlog "deja migre vers cette version"; cmd_verify; return; }
  cmd_plan || [[ "${FORCE_BUDGET:-0}" == 1 ]] || qdie "plan NO-GO (FORCE_BUDGET=1 pour passer outre en connaissance de cause)"
  confirm "Migrer $AI_PROJECT vers $TARGET_REF (profil $PROFILE) ?"
  local ts; ts=$(state_get ts); [[ -n "$ts" ]] || { ts=$(qts); mark "ts=$ts"; }
  # 1. sauvegarde : copie integrale V0.1 + etiquettes d'images de retour
  if ! step_done backup; then
    local b="$BACKUP_ROOT/pre-migration-$ts"
    mkdir -p "$b"; chmod 700 "$BACKUP_ROOT" "$b"
    cp -a "$LIVE_DIR" "$b/live"
    docker ps -a --filter "label=com.docker.compose.project=$AI_PROJECT" -q | xargs -r docker inspect > "$b/containers.json"
    docker ps --filter "label=com.docker.compose.project=$AI_PROJECT" --format '{{.Names}}' > "$b/running.txt"
    local id img
    for id in $(docker ps -aq --filter "label=com.docker.compose.project=$AI_PROJECT"); do
      img=$(docker inspect -f '{{.Config.Image}}' "$id")
      docker tag "$(docker inspect -f '{{.Image}}' "$id")" "${img%%:*}:pre-migration-$ts"
      echo "$img ${img%%:*}:pre-migration-$ts" >> "$b/images.txt"
    done
    sort -u -o "$b/images.txt" "$b/images.txt"
    mark "backup_dir=$b"; mark backup
    if [[ -n "${BACKUP_GPG_RECIPIENT:-}" ]]; then bash "$QDIR/q05-backup.sh"
    else qlog "q05-backup non lance (BACKUP_GPG_RECIPIENT absent) ; copie locale 0700 faite"; fi
  fi
  # 2. release + configuration (secrets copies, .env)
  local rel; rel=$(prepare_release); mark "release=$rel"
  # 3. bootstrap/preflight de la release, images tirees et construites AVANT toute coupure
  if ! step_done images; then
    (cd "$rel" && PROFILE="$PROFILE" bash scripts/01-bootstrap.sh)
    mapfile -t files < <(compose_files "$rel")
    (cd "$rel" && docker compose -p "$AI_PROJECT" "${files[@]}" config -q)
    (cd "$rel" && docker compose -p "$AI_PROJECT" "${files[@]}" pull --ignore-buildable)
    (cd "$rel" && docker compose -p "$AI_PROJECT" "${files[@]}" build gateway)
    mark images
  fi
  # 4. lever l'ambiguite : docker-compose.yml (orphelin) renomme, jamais supprime
  if [[ -f "$LIVE_DIR/docker-compose.yml" ]] && ! step_done compose-ambiguity; then
    mv "$LIVE_DIR/docker-compose.yml" "$LIVE_DIR/docker-compose.yml.disabled-$ts"
    mark compose-ambiguity
  fi
  # 5. bascule (arret V0.1 sans suppression de volume, demarrage release)
  require_reserve 0
  stop_ai_services
  mapfile -t files < <(compose_files "$rel")
  if ! (cd "$rel" && docker compose -p "$AI_PROJECT" "${files[@]}" up -d --no-build ollama gateway); then
    qlog "ECHEC demarrage : rollback"; bash "$QDIR/q04-rollback.sh"; exit 1
  fi
  if [[ "$PROFILE" == enterprise ]]; then
    (cd "$rel" && PROFILE=enterprise bash scripts/06-database.sh) || { bash "$QDIR/q04-rollback.sh"; exit 1; }
    (cd "$rel" && docker compose -p "$AI_PROJECT" "${files[@]}" up -d --no-build) || { bash "$QDIR/q04-rollback.sh"; exit 1; }
  fi
  # 6. verification, sinon retour arriere automatique
  if cmd_verify; then
    ln -sfn "$rel" "$RELEASES_DIR/current"
    mark "done=$(cat "$rel/.release-sha")"
    qlog "MIGRATION OK -> $rel"
  else
    qlog "VERIFICATION KO : rollback"; CONFIRM=oui bash "$QDIR/q04-rollback.sh"; exit 1
  fi
}

cmd_verify() {
  local rel; rel=$(state_get release); [[ -n "$rel" ]] || rel="$RELEASES_DIR/current"
  local fail=0 port=18080
  for _ in $(seq 1 45); do curl -fsS "http://127.0.0.1:$port/healthz" >/dev/null 2>&1 && break; sleep 2; done
  local oll; oll=$(docker ps -q --filter "label=com.docker.compose.project=$AI_PROJECT" --filter label=com.docker.compose.service=ollama)
  [[ -n "$oll" ]] || { qlog "FAIL ollama absent"; return 1; }
  local n; n=$(docker exec "$oll" ollama list | tail -n +2 | wc -l)
  (( n >= ${EXPECTED_MODELS:-4} )) && qlog "PASS modeles conserves ($n)" || { qlog "FAIL modeles : $n"; fail=1; }
  [[ "$(docker inspect -f '{{range .Mounts}}{{.Name}} {{end}}' "$oll")" == *"$MODELS_VOLUME"* ]] \
    && qlog "PASS volume $MODELS_VOLUME monte" || { qlog "FAIL volume modeles"; fail=1; }
  [[ -f "$rel/scripts/05-security.sh" ]] && { (cd "$rel" && bash scripts/05-security.sh) || fail=1; }
  for _ in $(seq 1 45); do curl -fsS "http://127.0.0.1:$port/readyz" >/dev/null 2>&1 && break; sleep 2; done
  curl -fsS "http://127.0.0.1:$port/readyz" >/dev/null && qlog "PASS readyz" || { qlog "FAIL readyz"; fail=1; }
  "$PY" "$QDIR/vps_guard.py" check || (( $? == 1 )) || fail=1
  mkdir -p "$EVIDENCE_DIR"
  QDIR="$QDIR" "$PY" -c 'import os,sys; sys.path.insert(0, os.environ["QDIR"]); import qlib
qlib.write_evidence(sys.argv[1], "migration-verify", {"pass": sys.argv[2] == "0", "models": int(sys.argv[3]),
  "release": sys.argv[4], "profile": sys.argv[5]})' "$EVIDENCE_DIR/migration-verify-$(qts).json" "$fail" "$n" "$rel" "$PROFILE"
  return $fail
}

case "$cmd" in
  plan) cmd_plan ;;
  apply) cmd_apply ;;
  verify) cmd_verify ;;
  rollback) bash "$QDIR/q04-rollback.sh" ;;
  *) qdie "commande inconnue : $cmd (plan|apply|verify|rollback)" ;;
esac
