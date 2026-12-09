#!/usr/bin/env bash
# Notification Telegram (V17), utilisée par le garde-fou mémoire (NOTIFY_CMD).
# Jeton : secrets/telegram_bot_token (0600), jamais en argument ni dans un journal.
# Usage : bash scripts/30-notify.sh "message"
. "$(dirname "$0")/lib.sh"
msg="${1:?message}"
token_file="${TELEGRAM_TOKEN_FILE:-secrets/telegram_bot_token}"
[[ -n "${TELEGRAM_CHAT_ID:-}" && -r "$token_file" ]] || { log "notification non configurée (ignorée)"; exit 0; }
[[ "$TELEGRAM_CHAT_ID" =~ ^-?[0-9]+$ ]] || die "TELEGRAM_CHAT_ID invalide"
# L'URL contenant le jeton est passée à curl par un fichier de configuration
# temporaire (0600), pas sur la ligne de commande (visible dans ps).
cfg=$(mktemp)
trap 'rm -f "$cfg"' EXIT
printf 'url = "https://api.telegram.org/bot%s/sendMessage"\n' "$(tr -d '\n' < "$token_file")" > "$cfg"
curl -sS -m 10 -o /dev/null -w '%{http_code}\n' -K "$cfg" \
  --data-urlencode "chat_id=$TELEGRAM_CHAT_ID" --data-urlencode "text=$msg" | grep -qx 200 \
  && log "notification envoyée" || log "notification en échec (sans effet sur l'action en cours)"
