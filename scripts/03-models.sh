#!/usr/bin/env bash
# Telecharge le modele principal configure (defaut qwen3:4b-q4_K_M, Apache-2.0).
# Le 0.6B optionnel est telecharge uniquement avec l'opt-in de qualification
# et si la memoire respecte la reserve hote (3 Gio minimum) + estimation (1 200 Mio).
. "$(dirname "$0")/lib.sh"
models=("$AI_MODEL")
if [[ "$AI_MODEL" == "qwen3:4b-q4_K_M" && "${QUALIFY_0_6B_FALLBACK:-0}" == 1 ]]; then
  reserve_mib="${HOST_RESERVE_MIB:-3072}"
  if (( reserve_mib < 3072 )); then reserve_mib=3072; fi
  fallback_min_kib=$(( (reserve_mib + 1200) * 1024 ))
  if (( $(mem_available_kib) >= fallback_min_kib )); then models+=("qwen3:0.6b")
  else log "qwen3:0.6b ignore : capacite inferieure a ${reserve_mib}+1200 Mio"; fi
fi
: > state/models.lock
for m in "${models[@]}"; do
  log "pull $m"
  compose exec -T ollama ollama pull "$m"
  compose exec -T ollama ollama show "$m" --modelfile | head -1 >/dev/null
  compose exec -T ollama ollama list | awk -v m="$m" '$1==m{print $1, $2, $3$4}' | tee -a state/models.lock
done
log "Modeles consignes dans state/models.lock (nom, id, taille)"
