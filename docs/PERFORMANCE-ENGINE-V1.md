# DSIG AI Performance Engine V1 — qualification en cours

Audit du 19 décembre 2026. Bases Git : Gateway `79c05ff63a5992e4af270dcae8190fe3f0d5e497`, GSP `82f2a3e`.
Aucun SSH vers OVH/Contabo, aucune modification de production. Les mesures de l'exploitant
(24 tests simples Qwen3 8B, 5–6 tokens/s, 15,88 s Gateway chaud, 12 Go limite, keep-alive 30 min)
ne sont pas remesurées ici. Aucun gain avant/après serveur ne peut être revendiqué.

## Architecture et contraintes

OVH conserve les applications, frontends, backends et bases. Contabo conserve uniquement
Gateway et moteur local (8 vCPU/24 Go, CPU). Le tunnel SSH existant est conservé. Ollama
n'a aucun port publié dans le compose versionné. Ce contrôle statique ne prouve pas l'état
réel du pare-feu, du réseau, ni du tunnel sur les hôtes. Ne pas supprimer les anciens services OVH.

## Constats et verdict de qualification

| Lot | État | Condition de passage en recette |
|---|---|---|
| P01 | Candidat testé localement | Démontrer SSE à travers tunnel, proxy, Ollama réel ; annulation et libération CPU |
| P02 | Dépend du candidat GSP | E2E navigateur sur GSP DEMO, contrôle proxy sans buffering |
| P03 | En cours | Français, contexte borné, qualité et taux de troncature mesurés |
| P04 | NO-GO changement de modèle | Registre git 4B par défaut, absent 8B/1.7B/gsp-qwen3. Comparer configuration effective, digest, exactitude et pics mémoire. Aucun modèle activé |
| P05 | NO-GO données réelles | GSP audit IA-5 atteste une erreur de calcul antérieure ; définir outils SQL/Python tenant/RBAC et tests exacts, jamais inférer un solde via LLM |
| P06 | Partiel | Gateway contient RAG et jobs ; GSP chat sans outils SQL ni FAQ prouvée. Cache par tenant + droits, RAG avec citations, rapports asynchrones à qualifier |
| P07 | GO outils locaux, NO-GO accélération runtime | 29 tests locaux du Dev Accelerator réussis ; correction adaptateur diagnostic `cause`/`signals`, 64/64 corpus réutilisé (pas indépendant). Réutiliser engine, lanes, guard, memory et delivery ; pas de nouveau service |
| P08 | Mesures stream locales | Métriques TTFT, file, chargement, tokens/s ; mesurer hôtes CPU/RAM et percentiles en recette |
| P09 | Banc de mesure prêt localement | Aucune charge serveur lancée ; 1/2/5, court/long, froid/chaud, exactitude et isolation réelle requis |
| P10 | NO-GO production | PR et CI complètes, tests réels DEMO, rollback éprouvé, approbation explicite |

## P04 — ne pas confondre modèles historiquement évalués et modèles qualifiés

0.6B : historique 8–10/16, NO-GO généraliste. 1.7B : 14/16 CI puis OOM sur ancien VPS, requalifier.
4B : historique 16/16, mais OOM et erreurs factuelles ultérieures ; requalifier. 8B référence
rapportée par l'exploitant, à confirmer sur Contabo. `gsp-qwen3:1.7b` non qualifié. BGE-M3
embeddings seulement ; score historique recall@3 .972/MRR .959. Conserver un seul modèle
résident et inférence unique ; respecter 12 Go et réserve hôte, puis mesurer avant d'envisager
la résidence simultanée. Le script historique OVH `q02-models.sh` refuse 8B et n'est pas à
exécuter sur Contabo. Aucun basculement automatique vers candidat non qualifié.

## P05/P06 — conception obligatoire avant accès aux données scolaires

Calculs financiers : Decimal/SQL à partir du livre des frais, remises autorisées et paiements
validés, devise et période explicites, filtres tenant/cycle/RBAC côté serveur, tests de référence
sur base jetable, aucun montant inventé. La réponse métier déterministe doit rester affichable
sans le modèle ; la reformulation ne peut modifier les montants. Statistiques non disponibles :
indiquer explicitement l'absence de source. Cache incluant tenant, rôle/permissions, version des
données et requête normalisée ; invalidation lors des mutations, jamais de cache inter-tenant.
Navigation : table des destinations validées et filtrées par les droits serveur. FAQ approuvée,
RAG avec citations, refus si non fondé. Jobs rapport asynchrones avec droits et tenant durables.
Le garde GSP `DSIG_AI_SYNTHETIC_DATA=1` demeure jusqu'à la validation DPIA.

## Mesure avant/après et critères proposés (non mesurés)

Utiliser `scripts/performance_engine_benchmark.py` via port loopback dédié DEMO, clés de test
temporaires distinctes dans variable `DSIG_BENCHMARK_KEYS` ; jamais les passer par CLI ni les
archiver. Même modèle/digest, contexte, prompt, cap, nombre de threads et paramètres. Baseline
JSON legacy, puis SSE ; une vague froid après attestation modèle absent, chaud après warmup.
Vagues 1/2/5, réponses courtes/longues, annulation et timeout ; rapport p50/p95 TTFT et durée
(aucun percentile des seuls succès présenté sans taux d'échec). À 5 utilisateurs le refus
contrôlé peut être préférable à l'OOM ; ne pas augmenter la parallélisation GPU/CPU aveuglément.

Cibles à ratifier après mesures : TTFT chaud P50 <= 3 s et P95 <= 6 s à concurrence 1 ;
> zéro fuite tenant, zéro calcul financier faux, zéro OOM, zéro réponse tronquée silencieusement.
Prometheus : `dsig_stream_ttft_seconds`, `dsig_stream_queue_seconds`, `dsig_stream_model_load_seconds`,
`dsig_stream_tokens_per_second`, `dsig_inference_seconds`. Les métriques HTTP historiques
mesurent l'arrivée des en-têtes, pas la fin SSE. Réconcilier CPU/mémoire cgroup via collecte côté
Contabo, vérifier le chargement à froid. Aucun contenu scolaire ni clé dans les rapports.

## Déploiement & rollback (à valider, non exécuté)

Ne jamais utiliser les scripts historiques OVH avec les paramètres Contabo sans vérification.
Créer une instance candidate isolée (image locale épinglée, projet `*-demo` distinct, port
loopback distinct, secrets synthétiques distincts). Ne pas lancer un second Ollama sur la
machine sans mesure mémoire ; utiliser un moteur de qualification autorisé en fenêtre dédiée.
Préflight avec `scripts/performance_engine_demo_preflight.sh` : inventaire sans secrets, refus
projets non DEMO. Capture des ID d'image des services strictement DEMO. Pour la mise en service
et rollback utiliser **uniquement** le projet de recette après validation de son compose réel :
`docker compose --env-file <env-demo> -p <projet-demo> -f <compose-demo> -f <override-image-verifie> up -d --no-deps --no-build --pull never <service-demo>`.
Sur Contabo service `gateway` uniquement, sur OVH service API puis frontend GSP DEMO, pas de
base/migration. Épingler l'ancien ID d'image dans l'override de rollback ; même commande.
Vérifier readiness, latence, authentification, quotas, flux complet, annulation, non-régression
JSON, et tunnel avant et après. Lorsque flux SSE traverse Caddy vérifier `curl -N` sur parcours
DEMO complet ; n'ajouter `flush_interval -1` que si buffering effectivement observé et après
validation du proxy (pas de changement automatique). Jamais `down -v`, purge, ou exposition Ollama.

Script candidat `scripts/performance_engine_demo_release.sh` : `plan` (lecture seule),
`apply` ou `rollback` (exigent `DSIG_CONFIRM_DEMO_RELEASE=I_CONFIRM_SYNTHETIC_DEMO`, rôle,
hôte exact, projet suffixé `-demo`, service strictement autorisé, image déjà locale et
épinglée par digest). Le fichier snapshot de rollback contient uniquement hôte, projet,
service, rôle et ID d'image. Syntaxe Bash et refus d'un projet non DEMO testés localement ;
aucune exécution Docker/VPS. L'exploitant doit valider au préalable le projet et les ports
réellement isolés. Le script ne qualifie pas la disponibilité et ne lance pas de rollback
automatique : les preuves de readiness et génération réelle sont obligatoires.

## Preuves locales (exécutées, non terrain)

- Gateway : 832 tests réussis, 2 échecs, 12 ignorés, 23 désélectionnés (suite hors intégration/ML/RAG).
  Les deux échecs (`test_backup_restore_roundtrip_and_tamper_detection` : GPG ;
  `test_offline_tasks_run_without_ollama` : statsmodels absent) reproduits sur le commit de référence intact.
  Ils ne sont pas déclarés verts. Sept tests streaming réussis, dont HTTP TCP loopback réel avec
  Ollama simulé : premier delta avant libération du générateur amont, fermeture à déconnexion.
- 10 tests banc de mesure réussis ; lint Ruff vert, SAST Bandit sans constat affiché.
- SDK TypeScript : build réussi, 25 tests réussis, 1 ignoré (E2E réel non connecté).
- GSP : 83 tests backend ciblés et 1543 frontend sur 226 fichiers, build et TypeScript valides.
  Réduction statique prompt système 707 à 361 caractères (48,9 %) ; gain de temps non mesuré.
- P07 : test `ci_eval.py` corrigé, 40/40 conception et 24/24 contrôle après adaptation sur corpus réutilisé.
- PRs brouillon : Gateway #131, GSP #850. Aucune fusion, aucune preuve de CI verte complète au moment de ce rapport.
