# Protocole de banc des modèles locaux (Q02) et protection du VPS (Q03)

> **État : protocole et outillage prêts, testés en CI. Aucune mesure
> d'inférence n'a encore été faite** : les services IA du VPS étaient arrêtés
> (`Exited (0)` à 19:54 UTC) et leur démarrage demande votre accord. Les
> résultats seront générés dans [RESULTATS.md](RESULTATS.md) à partir des
> fichiers de preuve. Aucun chiffre n'est écrit à la main.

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
