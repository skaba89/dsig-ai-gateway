# Admission des générations locales

L'admission de `/v1/chat` et de la génération RAG garde un seul appel actif par processus.
Les requêtes en attente sont bornées par `INFERENCE_MAX_WAITERS` et `INFERENCE_MAX_WAIT_S`.
Une saturation rend HTTP 429 avec `Retry-After`. Le profil Ultra-Lite utilise un seul
processus Gateway et un seul traitement Ollama à la fois.

Le paramètre `INFERENCE_APP_PRIORITIES` reçoit un objet JSON tel que
`{"tenant-dsig/application-pilote":5}`. La valeur va de 1 à 9, en ordre croissant de
priorité. Les applications absentes utilisent 0. Le tenant et l'application proviennent
de la clé authentifiée. À priorité égale, les requêtes suivent leur ordre d'arrivée.
Une priorité supérieure passe devant les requêtes déjà en attente lorsqu'une place se libère.
Le délai maximal s'applique à toutes les priorités.

La réserve mémoire hôte par défaut et la valeur minimale de `HOST_RESERVE_MIB` sont de
3 072 Mio. Un modèle à charger doit tenir au-delà de cette réserve. Un modèle résident
est également refusé lorsque la mémoire hôte est sous le plancher. La résidence est
revérifiée via `/api/ps` avant d'accorder ce crédit sur un appel ultérieur. Une réponse
illisible annule le crédit. Le [contrat des modèles résidents d'Ollama](https://docs.ollama.com/api/ps)
décrit le signal utilisé.

Pour un essai Linux isolé avec cgroup v2, monter en lecture seule un ancêtre du cgroup
d'Ollama dans la Gateway. Configurer `OLLAMA_CGROUP_ROOT` avec le chemin du montage et
`OLLAMA_CGROUP_GROUP` avec le chemin relatif du groupe effectif d'Ollama. Inclure tous les
ancêtres plafonnés dans le montage et vérifier `memory.max` et `memory.current` sur les groupes
plafonnés sous l'UID de la Gateway. La racine cgroup v2 du noyau expose `cgroup.controllers`
et ne fournit pas de plafond mémoire propre. Configurer les deux variables dans la même surcharge Compose. Une fois la
sonde activée, une lecture indisponible rend la génération indisponible (HTTP 503).
Le budget retient la limite la plus contraignante et le minimum de marge disponible sur
la hiérarchie observée. Le plafond Docker demeure la dernière limite d'exécution.

Les tests reproduisent une pression hiérarchique, un refus suivi d'une reprise,
l'expiration de la résidence, l'ordre de priorité et la course entre annulation et
attribution d'une place. Le scénario HTTP utilise un transport Ollama simulé.
Les profils GPU et multi-nœuds, le budget d'embeddings et la qualification de cette
sonde sur la cible restent à livrer.

## P0 — échec `rag-eval` : cause racine et profil à modèles séquentiels

Symptôme (run 48265492165) : `POST /v1/rag/query` → 503 `no_model_available`,
`qwen3:1.7b=insufficient_memory, qwen3:0.6b=disabled`.

Cause racine : la réserve hôte par défaut passe de 1 024 à **3 072 Mio** (V22, cohérent
avec la politique OVH). Charger qwen3:1.7b exige donc `MemAvailable ≥ 3 072 + 2 300 =
5 372 Mio`. Sur le runner (7 932 Mio, 6 906 disponibles au départ), PostgreSQL, pytest et
surtout **BGE-M3 resté résident** dans Ollama après la recherche (maintien par défaut de
5 minutes) font passer la mémoire disponible sous ce seuil. Le routeur refuse à juste
titre ; 0.6B n'est pas un repli possible car il n'est pas dans la liste blanche du test.
Le défaut n'est pas la protection mémoire mais l'absence de déchargement de l'embedding.

Correctif, sans abaisser aucun seuil ni activer aucun modèle :

- `SEQUENTIAL_MODELS=1` : la recherche RAG acquiert la place d'inférence avant la
  vectorisation et la garde jusqu'à la fin de la génération. L'indexation utilise
  la même place pour ses appels d'embedding. Le chat partage cette admission.
  BGE-M3 est appelé avec `keep_alive=0`. La passerelle demande son déchargement
  avant la génération et vérifie son absence via `/api/ps` dans le même budget
  de 10 s. Le routeur décide ensuite
  sur la mémoire réellement disponible ; si elle manque encore, 503 contrôlé.
  Métrique : `dsig_route_decisions_total{reason="embed_released"|"embed_still_resident"}`.
- Le test `rag-eval` déclare explicitement ce profil (identique au profil VPS) et
  consigne la mémoire hôte disponible avant chaque réponse.
- Registre embarqué au 2026-12-11 : `qwen3:4b-q4_K_M` (Apache-2.0, `memory_mib` 4 096,
  donc `MemAvailable ≥ 3 072 + 4 096 = 7 168 Mio`) est le modèle par défaut de
  `chat` et `rag_answer`. L'admission de `qwen3:1.7b` (2 300 Mio, 14/16) décrite
  ci-dessus est l'historique du correctif séquentiel. qwen3:0.6b (NO-GO comme
  modèle de réponse) n'est
  plus qu'un repli, utilisable seulement s'il figure dans `AI_ALLOWED_MODELS`.
  Auparavant, autoriser les deux faisait de 0.6B le défaut.

Non-régression (`tests/unit/test_sequential_models.py`, doublures d'Ollama) : déchargement
avant génération, absence de déchargement → 503 sans génération, déchargement en échec →
protection maintenue, repli plus léger explicitement autorisé, aucun modèle admissible,
repli désactivé signalé et non activé. La qualité réelle reste mesurée par `tests/rag_eval`.
