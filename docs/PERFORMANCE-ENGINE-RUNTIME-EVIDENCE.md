# DSIG Performance Engine — preuves runtime, P08/P09/P10

**Candidat, pas de qualification terrain.** Aucun accès OVH/Contabo dans ces tests.
Le projet Contabo historique peut être la production : ne jamais déduire qu'un projet
est isolé de son seul nom, de son hôte ou de `/opt/dsig-ai-gateway/source`. Utiliser
les paramètres et le compte DEMO confirmés par l'exploitant. Conserver le tunnel
SSH, ne publier aucun port Ollama, ne modifier ni base ni ancien service OVH.

## Réconciliation en lecture seule (sur l'hôte DEMO confirmé)

```bash
DSIG_INSPECT_DEMO_RUNTIME=I_CONFIRM_SYNTHETIC_DEMO \
  bash scripts/performance_engine_demo_preflight.sh contabo \
  "$DEMO_HOST" "$DEMO_PROJECT" "$DEMO_ENV_FILE" "$DEMO_COMPOSE_FILE" \
  "$DEMO_COMPOSE_OVERRIDE"
```

Le suffixe `-demo`, le nom d'hôte et les labels Compose doivent correspondre.
L'option inspect affiche uniquement AI_MODEL, AI_ALLOWED_MODELS, AI_NUM_THREAD
explicitement configurés, ID d'image, limite mémoire, allocation NanoCPUs et
ports runtime. Une limite mémoire ou NanoCPUs à zéro signifie non limitée par
ce paramètre ; les contrôles cgroup complémentaires sont nécessaires. Les valeurs
absentes peuvent provenir des défauts de l'application : **ne pas les inventer**.
Le contrôle des ports ne prouve ni le pare-feu, ni le tunnel, ni l'absence de
réseau ou volume partagé. Les erreurs de rendu Compose sont volontairement
masquées pour ne pas afficher de secrets ; diagnostiquer localement.

## Collecte corrélée sans action de déploiement

Créer un UUID par vague et le transférer (ce n'est pas un secret) au terminal
Contabo qui collecte et au poste qui exécute le benchmark via tunnel :

```bash
RUN_ID=$(python3 -c 'import uuid; print(uuid.uuid4())')
```

Sur Contabo DEMO, relever manuellement les cgroups v2 effectifs des seuls
conteneurs Gateway et Ollama autorisés : PID via `docker inspect --format
'{{.State.Pid}}' <conteneur confirmé>`, puis lire `/proc/<PID>/cgroup` (entrée
`0::...`) et utiliser son chemin absolu sous `/sys/fs/cgroup/`. Le script refuse
le cgroup racine, les chemins hors cgroup v2 et deux services sur le même groupe.
Si Ollama est partagé avec d'autres applications, ne pas lancer de benchmark de
charge sans fenêtre et accord d'exploitation ; l'attribution serait fausse.

```bash
python3 scripts/performance_engine_runtime_capture.py \
  --run-id "$RUN_ID" --confirm-demo ISOLATED_SYNTHETIC_DEMO \
  --duration 1800 --interval 1 \
  --cgroup "gateway=$GATEWAY_DEMO_CGROUP" --cgroup "ollama=$OLLAMA_DEMO_CGROUP" \
  --out "state/runtime-$RUN_ID.json"
```

Pendant la capture, sur le poste de mesure (port loopback du **tunnel DEMO**),
utiliser les cinq clés temporaires distinctes de `DSIG_BENCHMARK_KEYS` (ni dans
le terminal partagé, ni dans les rapports). Exemple d'une vague chaude :

```bash
python3 scripts/performance_engine_benchmark.py --run-id "$RUN_ID" \
  --target "http://127.0.0.1:$DEMO_TUNNEL_PORT" \
  --confirm-demo ISOLATED_SYNTHETIC_DEMO --phase warm --protocol sse \
  --case long --repeat 3 --concurrency 1 2 5 --model qwen3:8b \
  --out "state/stream-$RUN_ID.json"
```

Ajuster la durée de collecte à la durée maximale de la vague, vérifier que les
horloges des hôtes sont synchronisées ; ne pas relancer/recréer Ollama depuis
les scripts. Le modèle froid/chaud reste une attestation manuelle (inventaire
`ollama ps` avant et après). Mesurer également le même scénario en JSON legacy
avec un **nouvel** UUID, et enregistrer séparément l'annulation, le timeout et
les scénarios froids. Aucune valeur n'est extrapolée.

## Schémas d'évidence

| Champ | Benchmark `dsig_performance_benchmark_v1` | Runtime `dsig_performance_runtime_v1` |
|---|---|---|
| `run_id` | UUID de la vague | Identique au rapport client |
| `started_utc` | Début exécution | Premier échantillon |
| `timestamp_utc` / `ended_utc` | Fin client (`timestamp_utc`) | Dernier échantillon (`ended_utc`) |
| `samples` | Réponses HTTP et durées, TTFT, nombre de deltas, issue, modèle, tokens | Date/offset et compteurs CPU, RAM/swap, cgroup mémoire, événements oom/oom_kill, CPU intervalle |
| `summary` | n, P50/P95 des succès, TTFT observés, statuts et erreurs par concurrence/cas | pic CPU hôte, min MemAvailable, pic mémoire/CPU par cgroup, delta OOM |
| `verdict` / `capture_status` | `SAMPLES_OK` ou `ERRORS` | `CAPTURED` ou `INCOMPLETE` |
| `production_qualified` | toujours `false` | toujours `false` |

Le CPU hôte est un pourcentage agrégé 0–100 %, tandis que le CPU cgroup est en
pourcentage d'un cœur (8 cœurs entièrement occupés = 800 %). Les pics sont des
**pics échantillonnés**, pas des maxima garantis. Un compteur remis à zéro, un
cgroup recréé ou une lecture manquante produit des valeurs `null` ; un delta OOM
inconnu ne prouve jamais l'absence d'OOM. Les timestamps doivent couvrir toute
la vague, sinon l'évidence est incomplète. Aucun secret, chemin cgroup, PID,
contenu réponse ou donnée scolaire n'est enregistré. Les métriques Prometheus
serveur TTFT/file/chargement/génération doivent être collectées séparément :
le débit client est un débit effectif (latence bout en bout), pas le débit
intrinsèque du modèle.

## Vérifications locales reproductibles

`python -m unittest discover -s tests/unit -p 'test_performance_engine*.py' -v`

- Transport HTTP TCP réel sur loopback vers serveur synthétique : retards
  inter-deltas imposés et observés, huit requêtes sur les vagues 1/2/5 utilisateurs.
  Ne qualifie pas Ollama, Caddy ni les serveurs distants.
- Collecteur : fixtures cgroup v2, remise à zéro compteur, échantillonnage local
  réel `/proc` ; aucune mesure du VPS Contabo.
- Docker **simulé via PATH** : plan sans mutation, refus en absence de confirmation,
  projet non DEMO, ports exposés, mismatch label, tag mutable, inspection runtime
  sans valeur inconnue, apply et rollback vers l'ancien ID d'image avec `--no-deps
  --no-build --pull never`. Aucun appel au vrai Docker, aucune mise en service.

**NO-GO production** jusqu'aux tests terrain, couverture de mesures hôte, tests
sécurité et multi-tenant, CI verte, vérifications DEMO readiness et rollback réel,
et autorisation explicite. Lancer les scripts apply/rollback uniquement après
une validation indépendante des ports, réseaux, volumes, images, clés,
configuration et isolation des services DEMO.
