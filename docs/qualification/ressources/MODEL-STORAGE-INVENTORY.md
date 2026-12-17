# Stockage des modèles IA (R05, R13 à R18)

L'inventaire nominatif reste hors du dépôt. Ce document fixe la méthode et la politique.

## Inventaire (méthode)

`disk_audit.sh` liste les manifestes Ollama présents dans les volumes Docker
(`24-ollama-manifests.txt`) sans lire les poids. Pour chaque instance Ollama :
`OLLAMA_MAX_LOADED_MODELS`, `OLLAMA_NUM_PARALLEL`, `OLLAMA_KEEP_ALIVE` et la limite
mémoire du conteneur sont relevés avec `docker inspect` (variables `OLLAMA_*`
seulement, jamais l'environnement complet).

Constat du 17 décembre 2026 (sans détail nominatif) : **une seule** instance Ollama en
service, **un seul** modèle de génération (Qwen3 1,7B) et une variante métier qui en
partage les poids (aucune duplication), un modèle résident au plus, limite mémoire du
conteneur 2,5 Gio. Les autres passerelles de démonstration n'ont pas de moteur local.

## Politique

| Règle | Raison |
|---|---|
| Une instance Ollama partagée par VPS, un volume de modèles | pas de duplication de poids entre SaaS |
| `OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_NUM_PARALLEL=1` | un seul modèle résident ; mémoire bornée |
| Variantes métier par `Modelfile` (`FROM qwen3:…`) | partage du fichier de poids |
| Aucun `pull` automatique ; liste blanche dans `router/models.json` | pas de téléchargement multiple |
| Tout nouveau modèle : banc sur runner GitHub d'abord (`model-bench.yml`) | jamais de banc lourd sur la production |
| Ne jamais retirer un modèle en service ni la version précédente qualifiée | retour arrière |
| Qwen3 4B et 8B : NO-GO sur ce VPS (budget mémoire mesuré, réserve 3 Gio) | OOM global du 7 décembre |
| Index vectoriels : un schéma pgvector par SaaS, embeddings BGE-M3 partagés par le même moteur | pas de second moteur d'embeddings |

## Mesures attendues pour un changement de modèle (R14)

Taille disque, mémoire maximale du conteneur, latence P50/P95, jetons/s, exactitude
métier, qualité des citations, erreurs critiques, nombre d'OOM. Les mesures Qwen3 déjà
publiées sont dans [BENCHMARK.md](../BENCHMARK.md) et
[CAMPAIGN-G01-G30](../../CAMPAIGN-G01-G30.md#banc-des-modèles) ; aucun nouveau banc
n'a été lancé dans ce lot (charge du VPS : swap plein, mémoire disponible sous la
réserve de 3 Gio au moment de l'audit).
