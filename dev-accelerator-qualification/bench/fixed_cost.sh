#!/usr/bin/env bash
# Contexte fixe d'une session Claude Code : tokens d'entrée d'un appel minimal, selon la configuration.
# Usage : fixed_cost.sh <depot-sans-module> <depot-avec-module> [modele]
set -euo pipefail
plain="$1"; module="$2"; model="${3:-haiku}"
measure() {
  local name="$1" dir="$2"; shift 2
  (cd "$dir" && "$@" claude -p "Réponds exactement: OK" --model "$model" --output-format json \
    --no-session-persistence "${flags[@]}" </dev/null) |
    jq -ce --arg n "$name" --arg m "$model" '
      (if type=="array" then .[-1] else . end)
      | if .is_error or .subtype != "success" or .result != "OK" then error("appel non valide") else .usage end
      | [.input_tokens, .cache_creation_input_tokens, .cache_read_input_tokens]
      | if all(.[]; type=="number" and .>=0 and .==floor) and add>0
        then {configuration: $n, modele: $m, tokens_entree: add}
        else error("compteurs manquants ou invalides") end'
}
flags=(); measure "actuelle" "$plain" env
flags=(); measure "sans connecteurs claude.ai" "$plain" env ENABLE_CLAUDEAI_MCP_SERVERS=false
flags=(--strict-mcp-config); measure "sans aucun MCP" "$plain" env
flags=(--strict-mcp-config); measure "sans aucun MCP + module" "$module" env
flags=(--strict-mcp-config --disable-slash-commands); measure "sans MCP ni skills" "$plain" env
