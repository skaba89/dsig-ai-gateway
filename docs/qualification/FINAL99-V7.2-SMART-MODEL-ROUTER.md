# FINAL99 V7.2 — Smart Model Router, lot 12

## Périmètre

Le routeur métier est une **bibliothèque opt-in** (`gateway.router.qualified.QualifiedBusinessRouter`).
Il compose le routeur Ollama existant, le même `InferenceLimiter`, le backend de quotas
existant et le Business Quality Engine. Les contrats HTTP, le SDK, les paramètres par
défaut et le registre de modèles déployé ne sont pas modifiés. Le modèle brut n'est jamais
une source de vérité métier et aucun modèle n'est autorisé par cette PR.

## Exécution

1. L'application authentifie le `Principal` et charge une `BusinessSource` depuis une
   donnée autorisée, dans le tenant du principal. L'appelant fournit une fonction de
   contrôle du droit réel sur le sujet concerné (`authorize`), la politique BQE et ses
   fonctions de lecture de confiance. Ces objets ne proviennent jamais de données client.
2. La lecture déterministe est exécutée avant toute sonde Ollama, admission de calcul
   ou tentative modèle. En état `VERIFIED`, les spans littéraux (champ, début, fin) sont
   contrôlés et évalués par le BQE. Les états `CLARIFY`, `REVIEW_REQUIRED` et `REJECTED`
   ne sont jamais transformés en repli modèle. Le seul état éligible est `NEEDS_MODEL`
   **sans span partiel**.
3. Les sources et le rôle de chaque valeur doivent être indépendamment vérifiés. La
   fonction `verify` est une fonction de confiance métier prenant la source autorisée et
   une proposition JSON immuable. Elle doit valider les rôles, les identifiants et les
   ambiguïtés; retrouver au hasard la chaîne proposée dans le texte ne suffit pas.
   Le routeur construit lui-même les candidats BQE depuis les spans originaux. Les
   montants doivent être des spans numériques, sans symbole ambigu, et les devises
   sont corroborées séparément. Le CFA non spécifié, les dollars non spécifiés et les
   dates numériques ambiguës sont refusés par prudence dans cette interface legacy-BQE.
4. Si un repli est explicitement autorisé, l'ordre proposé est GSP 1.7B, Qwen3 4B, Qwen3 8B.
   Les autres variantes Qwen3 locales ne peuvent être ajoutées qu'explicitement à la liste
   du lot. Les modèles doivent être activés dans le registre existant ET approuvés pour
   la tâche, avec empreinte de modèle exacte observée via Ollama avant/après l'inférence.
   Deux appels au maximum, uniquement à des modèles distincts, dans le même créneau
   d'admission. Chaque appel réserve séparément le quota.
5. Le résultat modèle n'est rendu qu'après décodage JSON strict, concordance exacte
   avec les valeurs issues des spans indépendants et une deuxième évaluation BQE qui
   **conserve l'origine LLM**. Même ainsi le statut est `REVIEW_REQUIRED` et non une
   autorisation de paiement. Seules les valeurs corroborées, les spans, l'empreinte
   source, l'empreinte du rapport BQE et les empreintes des preuves d'approbation sortent.
   Aucun texte brut du modèle, aucun stream non validé, aucun effet métier.

Si un modèle retourne une réponse complète mais incorrecte, un autre modèle approuvé
peut proposer une réponse. Une panne de transport, une annulation ou un délai dépassé
pendant l'inférence ne déclenche pas d'autre appel: le moteur peut encore travailler.
L'instance de routeur métier reste en quarantaine pour les requêtes nécessitant un
modèle (`engine_reconciliation_required`), jusqu'à contrôle opérateur et reconstruction
de l'instance. Les traitements déterministes restent utilisables. Cette quarantaine
locale ne contrôle pas les autres processus ou routes legacy; il faut partager les
admissions et qualifier l'intégration complète avant toute activation.

## Approbations vérifiées

Le benchmark brut ne produit **jamais** d'autorisation automatique. Un approbateur
compétent valide les rapports avec au minimum 100 cas indépendants pour la tâche,
100% exécutés et réussis, aucune erreur critique, technique ou inter-tenant, et les
mesures réelles de mémoire maximale et de latence chaude/froide. Une approbation
`ModelApproval` est un enregistrement borné dans le temps qui lie cette preuve à :

- la tâche et le condensat de sa politique BQE ;
- le condensat du code du pipeline et le corpus indépendant figé ;
- le condensat de la configuration réellement observée (image, paramètres moteur,
  contexte, prompts, limites, etc.) ;
- le condensat du manifeste du modèle, le rapport de qualification, le réviseur
  et la date d'expiration ;
- le nombre de cas attendus/exécutés/réussis, les erreurs, les ressources, P99 froid
  et P95 chaud.

Aucune approbation n'est livrée. `load_approvals(manifest, evidence_dir=...)` valide le
schéma et vérifie chaque preuve content-addressed `<report_sha256>.json` dans le
répertoire de rapports. Le fichier d'approbations doit être fourni par le système
d'exploitation, en lecture seule et modifiable uniquement par l'opérateur autorisé.
Le hash garantit l'intégrité, **pas** la véracité ni la signature d'une approbation
non fiable. L'intégrateur doit vérifier les rapports et la provenance du corpus, et
calculer les empreintes du code/configuration actifs avant de construire le
`BusinessTask` et la sonde.

## Ressources et garde-fous

La `LinuxResourceProbe` lit, sans écrire, les limites hiérarchiques du cgroup v2,
la mémoire hôte disponible et la charge CPU moyenne. Pas de preuve de limite CPU/RAM,
pas de repli. La marge CPU issue de la charge moyenne est une estimation, pas une
garantie OS ; les limites cgroup sont les plafonds effectifs. Les valeurs par défaut
refusent une enveloppe moteur supérieure à deux vCPU et 4096 Mio, préservent au moins
3072 Mio et un vCPU estimé pour l'hôte, utilisent un budget global asynchrone de
30 secondes et un P95 chaud maximal de 10 secondes. Le pic mémoire mesuré est réservé
conservativement même pour un modèle supposé chaud. Les ressources sont relues à
l'admission; le budget froid mesuré doit tenir dans le temps restant, et un timeout
asynchrone unique borne l'attente, les inférences et les vérifications réseau.
Les lecteurs/autorisateurs synchrones de confiance doivent rester locaux et bornés.
Le budget de contexte utilise une estimation conservative par longueur UTF-8 et ne
dépassera pas le contexte configuré dans `OllamaClient`.

Le budget peut être rendu plus strict par l'intégrateur; toute augmentation des
plafonds et toute qualification du 4B/8B doivent être décidées après benchmark isolé.
Le code ne démarre pas de modèle, n'écrit pas dans les cgroups et ne modifie aucun
conteneur.

## Qualification

```bash
ruff check app/gateway/router/qualified.py app/gateway/llm.py tests/unit/test_qualified_business_router.py
bandit -q -c pyproject.toml -r app/gateway/router/qualified.py app/gateway/llm.py
python -m pytest -q tests/unit/test_qualified_business_router.py tests/unit/test_router.py tests/unit/test_quality_engine.py
```

Les tests exécutent les garde-fous, le vrai routeur/BQE, les budgets asynchrones et
des sondes sur fichiers cgroup de test. Ollama et le backend quota sont simulés pour
ces tests; ils ne constituent pas une mesure de qualité d'inférence, une qualification
Valkey réelle ou une preuve de débit. La qualification des modèles réels et
l'intégration de Gestion Scolaire Pro sont des lots séparés. En attendant, aucun
GO Enterprise ni changement de production.
