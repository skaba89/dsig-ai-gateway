# P04 — Qualification des modèles Contabo

## Périmètre et état au 19 décembre 2026

Le code de cette branche ne change ni `AI_MODEL`, ni les entrées de registre, ni les profils Compose,
ni la politique de repli, ni l'installation des modèles. Aucun accès à OVH ou Contabo nécessaire à la
vérification statique. Le registre versionné (`app/gateway/router/models.json`) donne encore
`qwen3:4b-q4_K_M` comme défaut de `chat` et `rag_answer`. Il ne contient pas les noms 8B, 1.7B et
`gsp-qwen3:1.7b`. Ne pas déduire le registre déployé de ce fichier : il faut une preuve du registre
opérateur et de la configuration du processus Contabo. La liste blanche `AI_ALLOWED_MODELS` ne
remplace pas une entrée de registre et `default_for` peut prendre le pas sur `AI_MODEL`.

| Modèle | Preuve de départ | Décision P04 avant mesure cible |
|---|---|---|
| Qwen3 8B | Exploitant : 24/24 tests simples, 5–6 tok/s, 15,88 s Gateway à chaud | Référence annoncée ; préserver la configuration actuelle. Réconcilier nom exact, registre et preuve avant toute promotion |
| Qwen3 0.6B | Ancien banc : 8–10/16, réponse générale NO-GO | Ne pas activer automatiquement |
| Qwen3 1.7B | Ancien banc : 14/16 CI, 21/24 VPS ; 21/30 et OOM le 12/12 | Requalifier à périmètre fermé ; aucun repli automatique |
| Qwen3 4B | 16/16 historique mais OOM sous ancienne configuration et limites factuelles | Requalifier sur Contabo, sans modifier la référence actuelle |
| gsp-qwen3:1.7b | Aucun rapport cible ici | Non qualifié ; relever le digest et le Modelfile sans secret avant mesure |
| BGE-M3 | Rappel@3=0,972 ; MRR@5=0,959, corpus synthétique historique | Embeddings uniquement ; budget et corpus scolaire à requalifier |

Ces chiffres historiques ne sont pas des mesures du nouveau VPS. Les rapports du dépôt attestent leurs
propres versions et environnements, pas les performances Contabo.

## Banc de justesse : `exact-answer@1`

`scripts/qualify.py` exige désormais une égalité de réponse complète, après normalisation Unicode NFC,
insensibilité à la casse, espaces Unicode et ponctuation finale. Exemple : `14` ne valide plus `4`,
`ships` ne valide plus `hi`, une négation ou une réponse supplémentaire ne valide plus le mot attendu.
La devise GNF est admise comme suffixe du montant de référence uniquement. Le rapport conserve les clés
existantes et ajoute `oracle_version`, `requested_model` et un digest SHA-256 déclaré (optionnel pour
les usages historiques, nécessaire au précontrôle), sans prétendre le vérifier. Une réponse d'un autre modèle ou une réponse
JSON mal formée est un échec. La qualification sans modèle explicite refuse un changement de modèle en
cours de banc. Les 429 réessayés sont signalés par `retried_429` ; le banc de charge analyse séparément
les refus. Les anciens rapports produits par l'oracle permissif ne valent pas une nouvelle preuve exacte.

Sur une **instance de qualification isolée**, accessible via port de boucle locale uniquement, le banc
utilise des cas synthétiques et une clé de scope `chat` déjà fournie par le mécanisme opérateur sécurisé :

```sh
python3 scripts/qualify.py --model qwen3:8b --model-digest "$MODEL_DIGEST" \
  --runs 3 --out state/p04-qwen3-8b.json
```

Adapter le tag au nom observé et répéter la même campagne par candidat, à froid puis à chaud. Une seule
instance Ollama de qualification à la fois sur un nœud disposant de ressources suffisantes. Ne pas lancer
le banc historique `scripts/qualification/q02-models.sh` sur le Contabo actif : il interdit 8B et son
mécanisme de protection peut arrêter des conteneurs. Ne jamais décharger la référence à chaud pour un essai
sans fenêtre et autorisation. Ne jamais ouvrir Ollama sur Internet ni toucher au tunnel SSH.

## Précontrôle de cohérence hors ligne

`scripts/qualification/check_model_profile.py` prend uniquement des entrées locales explicites : copie du
registre de recette sans secret, noms effectivement installés, `AI_MODEL` et allowlist déclarés par
l'opérateur, rapport exact par modèle de génération lié au digest déclaré dans l’inventaire, pic mémoire observé, plafond Ollama et mémoire
hôte disponible sans modèle résident. Il ne consulte pas Ollama, ne lit pas `.env`, ne change rien. Le banc réseau
refuse les hôtes hors boucle locale, les redirections et les proxies hérités.

Exemple de commande à adapter avec les valeurs **mesurées** dans l'instance de qualification :

```sh
python3 scripts/qualification/check_model_profile.py \
  --registry "$REGISTRY_COPY" --default qwen3:8b --allow qwen3:8b \
  --installed qwen3:8b --report state/p04-qwen3-8b.json \
  --digest qwen3:8b "$MODEL_DIGEST" --peak qwen3:8b "$PEAK_MIB" --available-mib "$AVAILABLE_COLD_MIB" \
  --ollama-limit-mib "$OLLAMA_LIMIT_MIB" --reserve-mib 3072
```

Répéter `--allow`, `--installed`, `--report`, `--digest` et `--peak` pour chaque candidat pertinent : les options
ne changent pas la configuration du service. Le contrôle échoue si le défaut déclaré est absent ou
remplacé par un autre défaut de registre, si un modèle autorisé est désactivé ou absent de l'inventaire,
si un repli automatique est configuré, si la mémoire mesurée manque ou excède le budget, ou si le
rapport exact n'est pas complet (chaque cas × au moins 3 tours, relecture des réponses) ou si le digest
déclaré ne correspond pas au rapport. Les digests complets, non les identifiants courts `ollama list`,
doivent être collectés et comparés par l’opérateur avant/après le banc : le contrôle statique ne vérifie
pas qu’un digest a été réellement servi. Il vérifie
une capacité **séquentielle** : une seule génération à la fois et jamais une résidence simultanée.
`STATIC_PASS_ONLY` n'est pas une autorisation de production et le rapport peut être falsifié sans
processus de collecte et de revue indépendant ; `STATIC_NO_GO` est bloquant.

## Critères supplémentaires hors banc

- Relever SHA du dépôt, digest des images et de chaque modèle exact, paramètres de prompt/version,
  versions Ollama et système, CPU effectif, contexte, threads, parallélisme, `keep_alive`.
- Contrôler séparément mémoire hôte et cgroup effectif : ≥3 072 Mio de réserve, pic par modèle,
  absence d'OOM/redémarrage ; pas de résidence simultanée avant mesure spécifique. Conserver
  l'admission existante et le mode séquentiel des embeddings si nécessaire.
- Mesurer TTFT, p50, p95, débit de génération, chargement, refus et annulations sur demandes courtes
  et longues, 1/2/5 utilisateurs, en incluant les refus dans le bilan. Les résultats doivent être
  associés aux mêmes prompts et paramètres ; ne pas assimiler réception d'en-têtes à TTFT.
- Pour les tâches métier : exactitude par oracle métier Python/SQL, navigation déterministe, refus
  lorsque les données ou sources manquent, protection tenant et absence de fuite. Le LLM ne calcule
  pas un solde de référence. Les réponses factuelles autonomes et RAG ont des portes distinctes.
- Pour BGE-M3 : corpus scolaire autorisé, pertinence et rappel/MRR, isolation tenant et refus hors
  corpus, stabilité et mémoire. Les 8 cas autonomes ne constituent pas une qualification embeddings.
- Pas d'activation des nouveaux modèles sans décision DSIG ; aucune nouvelle politique automatique
  de routage par taille tant que les capacités cibles n'ont pas été qualifiées et validées par usage.

## Verdict

Précontrôle local et tests d'oracle qualifiables ; qualification réelle des candidats, configuration
Contabo, bench de charge, SLO et déploiement restent NO-GO faute de preuves cibles indépendantes.
