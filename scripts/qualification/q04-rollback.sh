#!/usr/bin/env bash
# Q04 - Retour a l'installation Ultra-Lite V0.1 apres migration.
# Ne supprime AUCUN volume (modeles, pgdata, valkeydata restent intacts),
# ne touche a aucun autre projet. Restaure l'etat de marche d'avant migration
# (services arretes s'ils l'etaient).
. "$(dirname "$0")/qlib.sh"
RELEASES_DIR="${RELEASES_DIR:-/home/ubuntu/dsig-ai-gateway-releases}"
STATE="$RELEASES_DIR/migration.state"
[[ -f "$STATE" ]] || qdie "aucune migration consignee ($STATE)"
b=$(sed -n 's/^backup_dir=//p' "$STATE" | tail -1)
ts=$(sed -n 's/^ts=//p' "$STATE" | tail -1)
[[ -d "$b" ]] || qdie "sauvegarde pre-migration introuvable : $b"
confirm "Revenir a l'installation V0.1 ($b) ?"

stop_ai_services
# Images d'origine : etiquettes pre-migration remises sous leur nom initial.
while read -r orig saved; do
  [[ -n "$orig" ]] || continue
  docker image inspect "$saved" >/dev/null || qdie "image $saved introuvable"
  docker tag "$saved" "$orig"
done < "$b/images.txt"
# Fichier compose renomme pendant la migration : remis en place.
f="$LIVE_DIR/docker-compose.yml.disabled-$ts"
if [[ -f "$f" ]]; then mv "$f" "$LIVE_DIR/docker-compose.yml"; fi
# Configuration V0.1 restauree depuis la copie si elle a ete modifiee.
if ! diff -rq "$b/live/compose.yaml" "$LIVE_DIR/compose.yaml" >/dev/null 2>&1; then
  cp -p "$b/live/compose.yaml" "$LIVE_DIR/compose.yaml"
fi
(cd "$LIVE_DIR" && docker compose -p "$AI_PROJECT" -f compose.yaml up -d --no-build)
mapfile -t was_running < "$b/running.txt"
if ((${#was_running[@]} == 0)); then
  qlog "services IA arretes avant migration : remise a l'arret"
  stop_ai_services
else
  for _ in $(seq 1 30); do curl -fsS http://127.0.0.1:18080/healthz >/dev/null 2>&1 && break; sleep 2; done
  curl -fsS http://127.0.0.1:18080/healthz >/dev/null || qdie "rollback fait mais /healthz KO"
fi
echo "rollback=$(qts)" >> "$STATE"
sed -i '/^done=/d;/^compose-ambiguity$/d' "$STATE"
qlog "ROLLBACK OK"
