# Phase 8B.8 — candidature de qualification des performances

Ce lot exécute **de vraies requêtes HTTP vers une nouvelle passerelle de recette et son Ollama local**.
Il ne démarre, n'arrête, ne décharge, ne met à jour aucun modèle ni conteneur et ne contacte
aucune production. Les tests unitaires ne sont pas des mesures VPS et ne prouvent aucun SLA.

## Préconditions bloquantes

* Projet Docker local distinct nommé `phase8b-<id>-demo`, conteneurs étiquetés
  `com.docker.compose.project` et `com.docker.compose.service` (gateway/ollama).
* Les deux services partagent un réseau bridge interne, avec alias `ollama`. Tous leurs
  réseaux portent le préfixe du projet et ne contiennent aucun autre conteneur.
* La passerelle publie uniquement son port 8000 sur 127.0.0.1, et utilise
  `OLLAMA_URL=http://ollama:11434`. Ollama n'est pas publié, ou publie au plus son port
  11434 exclusivement sur 127.0.0.1 pour la qualification synthétique séparée.
* Volume modèle propre au projet (copie préalable des poids, pas de volume partagé);
  aucun montage inscriptible du Gateway hormis tmpfs /tmp. Limites explicites CPU/RAM
  pour les deux services, cgroup v2 et réserve hôte 3 Gio (à froid, réserve + plafond Ollama).
* Modèle installé dans le conteneur isolé: `gsp-qwen3:1.7b`, déclaré dans
  `AI_MODEL`, `AI_ALLOWED_MODELS` et le registre candidat `MODELS_FILE` avec tâche chat.
* Deux clés synthétiques temporaires distinctes de scope chat dans
  `DSIG_BENCHMARK_KEYS` (tableau JSON), injectées en environnement sans afficher leurs valeurs.
  Aucune clé de production. Une pause de 6 s par défaut évite de fausser le rate limiting.
* Lancer avant toute autre inférence: la résidence du modèle est observée par
  `docker exec` **dans Ollama candidat seulement**. Si un modèle est déjà chargé, le gate refuse
  plutôt que de le décharger. Ne pas exécuter d'autre charge d'inférence en même temps.

Exécution sous le Python équipé de httpx des tests du dépôt:

```bash
python scripts/phase8b_performance_gate.py \
  --project "$PROJECT" --target "http://127.0.0.1:$CANDIDATE_PORT" \
  --model gsp-qwen3:1.7b --confirm-demo ISOLATED_SYNTHETIC_DEMO \
  --repeat 5 --out "$REPORT/performance-8b8.json"
```

La commande ne crée pas le projet de recette. Le script opérateur de qualification doit
provisionner ces préconditions et préserver la production. Ne jamais substituer le port
d'un Gateway de production. Le fichier de sortie doit être neuf, créé en permissions privées.

## Mesures et seuils proposés pour le gate candidat

Requêtes synthétiques scolaires courtes, `max_tokens=48`, un échantillon froid JSON,
puis cinq vagues par protocole (JSON/SSE) et par concurrence (1/2), soit 31 requêtes.
`--repeat 3` est une qualification rapide (19 requêtes), avec n conservé dans le rapport.
Le P95 est de rang supérieur (nearest rank) et sur un petit échantillon peut être le maximum.
Les seuils sont des **critères de candidature**, non des engagements commerciaux.

| Groupe | P95 latence client | P95 TTFT SSE |
| --- | ---: | ---: |
| Froid JSON (n=1) | 45 s | N/A |
| Chaud c=1 JSON / SSE | 15 s | 8 s |
| Chaud c=2 JSON / SSE | 30 s | 20 s |

Toutes les réponses doivent réussir, correspondre au modèle demandé et contenir des
tokens générés. Les timeouts, HTTP 429/5xx, erreurs SSE, réponses tronquées ou échantillons
manquants imposent NO_GO; aucune relance automatique ne masque l'erreur. L'échantillonnage
proc/cgroup (0,5 s) vérifie la réserve RAM, les pics RAM/CPU et les compteurs d'OOM.
Un changement d'identité/démarrage des deux conteneurs candidats invalide la mesure.

Le rapport JSON conserve les mesures par tentative (pas le prompt, réponse, clé, texte
d'erreur ni ID de requête), le P50/P95, les comptages, les tokens/s effectifs côté client,
et le résumé ressources. Il ne contient pas la configuration Docker/les secrets.
Seul `ISOLATED_PERFORMANCE_PASS` entraîne code retour 0. Le verdict `production_qualified`
reste toujours false. Une qualification prolongée, saturation, quotas et comparaison
avant/après sous conditions matériel équivalentes restent des chantiers séparés;
le test ne valide ni SLA, ni exactitude métier, ni isolation multi-tenant applicative.

## Vérification locale

```bash
python -m pytest -q tests/unit/test_phase8b_performance_gate.py
ruff check scripts/phase8b_performance_gate.py tests/unit/test_phase8b_performance_gate.py
```

Aucun résultat chiffré réel n'est annoncé avant le lancement effectif sur le VPS de recette.
