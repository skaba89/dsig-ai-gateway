#!/usr/bin/env bash
# Telecharge et qualifie le modele configure (defaut qwen3:0.6b, Apache-2.0).
# qwen3:1.7b n'est tente que si QUALIFY_1_7B=1 ET >= 4 Gio disponibles.
. "$(dirname "$0")/lib.sh"
models=("$AI_MODEL")
if [[ "${QUALIFY_1_7B:-0}" == 1 ]]; then
  if (( $(mem_available_kib) >= 4*1024*1024 )); then models+=("qwen3:1.7b")
  else log "qwen3:1.7b ignore : moins de 4 Gio disponibles"; fi
fi
: > state/models.lock
for m in "${models[@]}"; do
  log "pull $m"
  compose exec -T ollama ollama pull "$m"
  compose exec -T ollama ollama show "$m" --modelfile | head -1 >/dev/null
  compose exec -T ollama ollama list | awk -v m="$m" '$1==m{print $1, $2, $3$4}' | tee -a state/models.lock
done
log "Modeles consignes dans state/models.lock (nom, id, taille)"
