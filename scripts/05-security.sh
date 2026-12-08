#!/usr/bin/env bash
# Controles de securite boite noire sur l'instance locale.
. "$(dirname "$0")/lib.sh"
export url="http://127.0.0.1:${GATEWAY_PORT}"
# Jeton volontairement invalide, genere a l execution (aucun litteral dans le depot).
bad_token=$(python3 -c "import secrets;print(secrets.token_hex(24))")
export bad_token
fail=0
check() { if eval "$2"; then log "PASS $1"; else log "FAIL $1"; fail=1; fi; }
code() { curl -sS -o /dev/null -w '%{http_code}' "$@"; }
check "sans cle -> 401" '[[ $(code -H "Content-Type: application/json" -d "{\"prompt\":\"t\"}" $url/v1/chat) == 401 ]]'
check "cle invalide -> 401" '[[ $(code -H "Authorization: Bearer $bad_token" -H "Content-Type: application/json" -d "{\"prompt\":\"t\"}" $url/v1/chat) == 401 ]]'
check "corps > limite -> 413" '[[ $(python3 -c "print(\"{\\\"prompt\\\":\\\"\"+\"a\"*40000+\"\\\"}\")" | code -H "Content-Type: application/json" --data-binary @- $url/v1/chat) == 413 ]]'
check "OpenAPI non expose" '[[ $(code $url/v1/openapi.json) == 404 ]]'
# Aucun port de l'hote ne doit mener a Ollama (docker port liste les ports PUBLIES).
check "Ollama non publie" '[[ -z "$(docker port "$(compose ps -q ollama)" 2>/dev/null)" ]]'
check "passerelle liee a 127.0.0.1 uniquement" '[[ "$(compose port gateway 8000)" == 127.0.0.1:* ]]'
check "passerelle non root" '[[ "$(compose exec -T gateway id -u)" != 0 ]]'
check "keys.json en 0600" '[[ "$(stat -c %a secrets/keys.json)" == 600 ]]'
exit $fail
