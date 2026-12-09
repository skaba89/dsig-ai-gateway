# Évaluation RAG mesurée (V06)

Workflow `rag-eval` (`.github/workflows/rag-eval.yml`), exécution **48231583485**
(2026-12-09), artefact `rag-eval.json`. **Runner GitHub, pas le VPS.**

## Conditions

- Ollama 0.40.21, CPU, conteneur limité à **2 Gio**, `OLLAMA_MAX_LOADED_MODELS=1`,
  `OLLAMA_NUM_PARALLEL=1` (contraintes du VPS).
- BGE-M3 (MIT, 1024 dim) et qwen3:1.7b (Apache-2.0) réels ; pgvector 1.0.0 / PostgreSQL 17 réels.
- Code réel : `rag.ingest`, `rag.search`, route `/v1/rag/query` de la passerelle.
- Corpus **synthétique annoté** (`tests/rag_eval/corpus.json`) : 12 documents des domaines DSIG,
  36 questions **reformulées**, 6 questions à réponse vérifiable, 4 hors corpus.
  Mesure de la chaîne et des modèles, **pas** de la pertinence sur des documents clients.
- Seuils déclarés avant la première mesure : rappel@3 ≥ 0,85 ; MRR@5 ≥ 0,75 ;
  réponses ≥ 5/6 ; refus ≥ 3/4.

## Résultats

| Récupération (36 questions) | BGE-M3 | Référence lexicale (test) |
|---|---|---|
| rappel@1 | **0,944** | 0,389 |
| rappel@3 | **0,972** | 0,722 |
| MRR@5 | **0,959** | 0,557 |
| latence médiane d'une recherche | 0,09 s | 0,001 s |
| ingestion des 12 documents | 11,6 s | — |

Échecs BGE-M3 au rang 1 : « remise pour les familles nombreuses » (absent du top 3)
et « résultats du laboratoire » (rang 3).

| Génération (qwen3:1.7b) | Résultat |
|---|---|
| réponses exactes **et** document attendu cité | **6/6** |
| questions hors corpus refusées | **4/4** (3 sans appel au modèle, 1 refus par le modèle) |
| latence médiane d'une réponse | 21,5 s (runner CPU) |
| pic mémoire Ollama (2 modèles en alternance) | **1 831 Mio / 2 048**, aucun OOM |

## Constats

1. **`min_score` ne sépare pas seul le hors-corpus** : score du premier extrait
   hors corpus jusqu'à 0,514, contre 0,444 au minimum pour une question couverte.
   Le seuil par défaut (0,35) est conservé ; le refus repose aussi sur le prompt
   (« réponds exactement … ») et a fonctionné ici. Aucune valeur n'a été changée.
2. Avec le RAG, qwen3:1.7b répond juste et cite sa source sur les faits du corpus ;
   sans RAG il échouait aux questions de connaissance (rapport V20). Le RAG est la condition
   d'usage de 1.7B pour les questions factuelles.
3. Une réponse prend environ 20 s sur CPU : usage asynchrone ou interactif tolérant,
   une seule inférence simultanée.

## Reste à prouver

Même mesure **sur le VPS** (latence, coexistence mémoire avec les SaaS) ; corpus réel
DSIG annoté par un métier ; OCR de documents scannés réels en amont.
