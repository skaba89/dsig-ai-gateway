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
3 072 Mio. Un modèle à charger doit tenir au-delà de cette réserve. La résidence est
revérifiée via `/api/ps` avant d'accorder ce crédit sur un appel ultérieur. Une réponse
illisible annule le crédit. Le [contrat des modèles résidents d'Ollama](https://docs.ollama.com/api/ps)
décrit le signal utilisé.

Pour un essai Linux isolé avec cgroup v2, monter en lecture seule un ancêtre du cgroup
d'Ollama dans la Gateway. Configurer `OLLAMA_CGROUP_ROOT` avec le chemin du montage et
`OLLAMA_CGROUP_GROUP` avec le chemin relatif du groupe effectif d'Ollama. Inclure tous les
ancêtres plafonnés dans le montage et vérifier `memory.max` et `memory.current` sous l'UID
de la Gateway. Configurer les deux variables dans la même surcharge Compose. Une fois la
sonde activée, une lecture indisponible rend la génération indisponible (HTTP 503).
Le budget retient la limite la plus contraignante et le minimum de marge disponible sur
la hiérarchie observée. Le plafond Docker demeure la dernière limite d'exécution.

Les tests reproduisent une pression hiérarchique, un refus suivi d'une reprise,
l'expiration de la résidence, l'ordre de priorité et la course entre annulation et
attribution d'une place. Le scénario HTTP utilise un transport Ollama simulé.
Les profils GPU et multi-nœuds, le budget d'embeddings et la qualification de cette
sonde sur la cible restent à livrer.
