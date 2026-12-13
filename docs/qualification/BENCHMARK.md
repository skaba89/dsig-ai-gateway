# Protocole de banc des modèles locaux (Q02) et protection du VPS (Q03)

> **État : mesuré sur le VPS le 2026-12-12**, conteneur installé (Ollama 0.40.21,
> 2 Gio, 2 CPU, contexte 2048). Détail et preuves : [RESULTATS.md](RESULTATS.md).

## Mesures du 2026-12-12

| Modèle | Exactitude | Débit médian | p95 des cas | Stabilité |
|---|---|---|---|---|
| qwen3:0.6b | 21/30 | 4,84 tok/s (seuil 5) | 13,0 s | rafale de 6 acceptée |
| qwen3:1.7b | 21/30 | 2,40 tok/s | 60,6 s (seuil 30) | arrêt sur pression mémoire en rafale de 6 ; moteur **tué** (OOM du conteneur) après environ 20 min de factures |
| bge-m3 | 8/8 triplets, 1 024 dim. | 0,38 s par texte | — | aucun incident |

- Réserve de 3 Gio tenue partout : minimum relevé 3 458 Mio.
- Trois arrêts par le garde-fou : pic CPU isolé (seuil temporisé depuis à
  5 relevés), pression mémoire, OOM du conteneur.
- Erreurs répétées du 1.7B : capitale de la Guinée, délai de 30 jours, et
  TVA de 18 % sur 100 000 GNF donnée à 180 000 au lieu de 18 000.
- Le conteneur installé n'a pas `LLAMA_ARG_CACHE_RAM` (plafond ajouté par #106).
  C'est la cause probable de l'OOM, **à confirmer** par un nouvel essai.
- Q07 (métier) : interrompu deux fois, aucun résultat LLM exploitable.

## Politique des modèles sur le VPS actuel

| Modèle | Taille | Décision |
|---|---|---|
| `qwen3:0.6b` | 0,49 Gio | testé |
| `bge-m3:latest` | 1,08 Gio | testé (embeddings) |
| `qwen3:4b` | 2,33 Gio | **seulement avec `ALLOW_4B=1`** si la prévérification passe : besoin estimé `taille × 1,2 + 0,5 Gio` ≈ 3,3 Gio, tout en gardant 3 Gio libres sur l'hôte **et** une limite mémoire du conteneur suffisante. Avec environ 6 Gio disponibles, elle **échoue** aujourd'hui (Q01 §7), et la limite V0.1 de 1 792 Mio interdit de toute façon le chargement |
| `qwen3:8b` | 4,87 Gio | **refusé** par `q02-models.sh` et `bench_models.py` |

## Ce qui est mesuré (`bench_models.py`)

| Mesure | Méthode |
|---|---|
| Chargement à froid | déchargement de tous les modèles, puis requête minimale : `load_duration` d'Ollama et durée murale |
| Latence, TTFT | réponse en flux NDJSON : instant du premier jeton, durée totale |
| Tokens/s | `eval_count / eval_duration` (génération) et `prompt_eval_count / prompt_eval_duration` |
| CPU | `cpu.stat` du cgroup du conteneur ollama : moyenne et pic (fenêtres de 0,5 s), en cœurs |
| Pic mémoire | `memory.current` du cgroup échantillonné toutes les 0,2 s ; `MemAvailable` minimum de l'hôte |
| Exactitude | 10 cas en français à contrôle déterministe (calcul, TVA, date, classification, JSON, traduction, refus d'inventer), sur `--runs` tours, `temperature=0`, `seed=42`, `think=false` si supporté |
| Qualité du français | heuristique reproductible : mots outils FR/EN, caractères CJK, fuite de `<think>` ; réponses archivées pour une relecture humaine |
| Gestion des erreurs | modèle inconnu (404), requête invalide (400), contexte dépassé (environ 8 000 jetons pour 2 048), délai client dépassé, puis reprise du service |
| Déchargement | `keep_alive=0`, attente que `/api/ps` soit vide, mémoire du conteneur avant et après |
| Concurrence | 1, 2 et 4 requêtes simultanées : latences p50/p95, débit agrégé, échecs |
| Saturation | rafale de 6 requêtes, au-delà de `NUM_PARALLEL + MAX_QUEUE` en V0.1 : rejets attendus (HTTP 503), serveur vivant ensuite |
| BGE-M3 | dimension, latence par lot (1, 8, 24 textes), textes/s, 8 triplets sémantiques FR (positif plus proche que négatif) |

## Protection pendant le banc (Q03)

- `vps_guard.py watch --enforce` tourne en parallèle (échantillon toutes les 2 s) :
  - **CRIT** si `MemAvailable < 3 072 Mio`, PSI `full avg10 ≥ 5`, CPU hôte ≥ 98 %, disque < 5 Gio, **nouvel OOM noyau**, ou une application DSIG qui s'arrête, devient `unhealthy` ou redémarre ;
  - en CRIT : déchargement des modèles, puis `docker stop` de `ollama`, `worker` et `ml-worker` du **seul** projet `dsig-ai-gateway`. La passerelle reste en marche (`/readyz` renvoie 503).
- Le banc a son propre échantillonneur (toutes les 0,2 s) et s'interrompt (`ReserveBreach`) avant la mise en sécurité.
- Plafonds codés en dur :
  - réserve ≥ 3 Gio ;
  - concurrence ≤ 8 ;
  - rafale ≤ 12 ;
  - sondes applicatives ≤ 30 requêtes à 2 req/s au maximum.
- Garde-fou permanent (optionnel) : `q03-guard.sh systemd-units` affiche un service et un timer d'une minute, sans critère CPU. **Un seul garde-fou permanent** doit être actif : celui de V11-A ou celui-ci (voir AUDIT-Q01 §8).

## Exécution

```bash
cd /home/ubuntu/dsig-ai-gateway-q2/wt
bash scripts/qualification/q03-guard.sh check               # état du VPS
START_AI=oui bash scripts/qualification/q02-models.sh       # démarre le SEUL conteneur ollama existant si arrêté
bash scripts/qualification/q07-business.sh                  # qualification métier (Q07)
bash scripts/qualification/q08-report.sh                    # → docs/qualification/RESULTATS.md
```

`q02-models.sh` enchaîne : référence du garde-fou, référence des applications
(IA au repos), banc sous surveillance, mesure des applications **pendant** le
banc, puis verdict de non-régression. Les preuves sont écrites dans
`state/qualification/run-<ts>/` (0700). Comptez environ 10 à 20 minutes pour
`qwen3:0.6b` + `bge-m3` avec `RUNS=3`. **Ces chiffres seront mesurés, non
supposés.**

Les mesures en configuration V0.1 (Ollama limité à 1 CPU et 1 792 Mio)
sous-estiment ce qu'obtiendrait la configuration cible (2 CPU) : le rapport
indique la configuration réellement mesurée (`container.cpus`,
`container.mem_limit_gib`).

## Essai du 13 décembre 2026 : cache des invites plafonné (#106)

Objectif : vérifier la stabilité mémoire de `qwen3:1.7b` sur 40 requêtes avec
`LLAMA_ARG_CACHE_RAM=256`, conteneur jetable limité à 2 Gio et 2 CPU.

**Résultat : non concluant, aucune requête terminée.** Le garde-fou a arrêté le
conteneur pendant le premier chargement du modèle : pression mémoire de l'hôte
`PSI full avg10 = 5,27` (seuil 5). La réserve était respectée (4 208 Mio
disponibles pour 3 072 exigés) et aucun OOM n'a eu lieu dans le conteneur
(886 Mio au plus). Cet essai ne dit donc rien sur l'effet du plafond de cache.
Le swap de l'hôte, relevé une demi-minute plus tard environ, était plein.
