# Recherche et diagnostic locaux

Depuis la racine d’un clone approuvé, avec Python 3.10+ et Git, lancer les commandes suivantes. Le shell illustré est Bash. Sous Windows, employer Python en mode UTF-8 et garder le journal JSONL hors du dépôt.

```sh
python3 dev-accelerator/engine.py context OllamaClient --budget 4000 2>> "$HOME/dsig.jsonl"
python3 dev-accelerator/engine.py dashboard < "$HOME/dsig.jsonl"
python3 dev-accelerator/engine.py usage --since 2026-12-13
python3 dev-accelerator/engine.py logs < build.log
python3 dev-accelerator/engine.py ci "$RUN_ID"
python3 dev-accelerator/engine.py test tests/unit/test_router.py
```

Le budget porte sur les octets UTF-8 des lignes complètes, références comprises. Recherche littérale, première occurrence de chaque texte après retrait des espaces périphériques. Aucun index persistant. ripgrep est utilisé s'il est installé, sinon git grep. Tout fichier texte suivi de 256 Kio maximum est admissible, quelle que soit l'organisation du dépôt. Les liens, dossiers de secrets, dépendances et sorties générées usuelles sont filtrés. Le champ omitted sur stderr compte les lignes écartées (doublon, sensible, budget) : une omission n'est jamais silencieuse. Les heuristiques ne détectent pas tous les secrets. Relire toute sortie avant réutilisation et conserver localement. Un résultat vide vaut 1, une erreur technique vaut 2.

Le tableau agrège par opération le temps écoulé en ms, les sorties de code zéro, les processus externes lancés directement et les octets produits par le moteur. Le journal compact sur stderr exclut requêtes et contenu. Isoler les diagnostics éventuels de pytest avant agrégation. Les tokens se lisent avec usage ; les coûts et la qualité fonctionnelle restent inconnus. Le temps porte sur le traitement après analyse des arguments.

Le mode usage additionne les tokens déclarés par Claude Code et Codex dans leurs journaux locaux (~/.claude/projects, ~/.codex/sessions), pour le dépôt courant ou pour tous avec --all, depuis la date UTC donnée par --since. Les réponses répétées ne comptent qu'une fois. Il n'affiche que des compteurs, jamais de contenu, et n'envoie rien. Les tokens lus en cache sont séparés car ils coûtent moins cher. Ni coût, ni limite d'abonnement, ni donnée Cursor : ces valeurs ne figurent pas dans ces journaux.

Le mode ci nécessite gh authentifié en lecture Actions au dépôt courant ou à celui de --repo. Il lit les étapes échouées en mémoire et retourne un échec même après diagnostic. Il passe par l'API des jobs, car gh run view --log-failed peut rendre un texte vide sans erreur. Il rend pour chaque job la cause (reseau, securite, lint, test, seuil, autre), l'action utile et un extrait expurgé de 2 000 caractères. La cause est une piste à confronter à l'extrait. Le mode logs lit stdin et retourne 1 sur signal. Aucun résumé ne valide une CI. Choisir dans targets un fichier de test revu puis lancer test dans un environnement isolé avec les dépendances du projet. pytest conserve sa sortie et son statut. Rejouer ensuite les contrôles complets obligatoires.

## Choix techniques

Tree-sitter apporterait une sélection syntaxique des symboles homonymes mais impose des grammaires par langage. Serena MCP ajouterait un processus et des outils d’accès au dépôt. Aucune installation ni mesure comparative. Reconsidérer après mesure des ambiguïtés de recherche, revue des sources et limitation des droits.

Pour Ollama, privilégier les compteurs déterministes pour logs et classification. Pour documentation, extraction et préparation de contexte, tester ultérieurement sur corpus public avec vérification humaine des références et des omissions. Passer par POST /v1/chat avec le scope chat, limites et quotas existants, jamais directement par le client interne. Aucune requête, capacité réservée ou économie démontrée. La qualification locale reste ouverte.

## Performance Engine V1 — phase 2 (P07)

Le diagnostic local de CI reste un outil développeur : aucune instance permanente,
aucun appel à Ollama et aucune clé de fournisseur ne sont nécessaires. En cas d'échec
mixte, une erreur de sécurité, de lint ou de test attestée prime sur une simple
mention d'un registre de conteneurs. Une URL présente dans un journal n'est pas
une preuve de panne réseau ; ne relancer automatiquement ni les contrôles ni une PR
sur cette seule base.

Preuves locales du candidat : 31 tests unitaires (dont 2 régressions reproduites
avant correction), corpus historique de qualification 40/40 + 24/24 sans perte
par rapport au commit de référence. Ce corpus a déjà servi à des réglages : ce
n'est pas un holdout indépendant. Aucun gain de temps chatbot, de tokens Ollama,
ni de coût fournisseur n'est démontré par ces tests.

Utilisation : en cas de CI rouge, lancer le diagnostic local sur un journal
autorisé, reproduire la cible affichée, corriger la cause et relancer les tests.
Ne pas publier le contenu brut des logs, même en cas d'erreur.

## DEV07 — Historique compact

Depuis la racine du dépôt, résumer les événements JSONL du moteur avant de reprendre une tâche.

```sh
python3 dev-accelerator/engine.py history --budget 512 < "$HOME/dsig.jsonl"
```

Utiliser un journal par dépôt et uniquement les événements JSON du moteur. Conserver le fichier source pour
le tableau de bord et le diagnostic. Les champs libres, les requêtes, les temps et les coûts sont exclus du résumé.
Le budget inclut le saut de ligne final en UTF-8 (4 000 octets par défaut, plafond de 65 536).

- `tasks` et `nonzero` comptent toutes les opérations et les sorties non nulles par type.
- `omitted` additionne les lignes de contexte omises par cause.
- `recent` conserve les séries consécutives les plus récentes dans l'ordre chronologique.
  Chaque triplet donne l'opération, le code de sortie et le nombre de répétitions.
- `older` compte les événements exclus de ce détail. Les totaux les incluent toujours.

Le code de sortie vaut 0 si tous les événements ont réussi ou si le journal est vide. Il vaut 1 dès qu'une
sortie non nulle est présente, y compris pour une recherche sans résultat. Un événement invalide ou un budget
insuffisant pour les compteurs obligatoires donne 2 sans résumé partiel. Un résumé ne vaut pas validation CI.

## Localiser une déclaration Python

```sh
python3 dev-accelerator/engine.py symbol ValkeyQuotas._release --budget 512
python3 dev-accelerator/engine.py symbol OllamaClient
```

Utiliser cette commande pour obtenir le chemin, le numéro de ligne et le nom qualifié d'une classe ou
d'une fonction. Un nom simple conserve les homonymes. Un nom qualifié sélectionne le suffixe exact.
Les recherches de références ou de corps de fonctions restent accessibles avec `context`.

Le moteur présélectionne les fichiers Python suivis avec ripgrep ou git grep, puis analyse leur syntaxe
avec la bibliothèque standard. Il ne les importe pas. Il exclut aussi les noms de fichiers sensibles.
Le résultat ne contient ni corps, ni commentaires, ni valeurs par défaut. Les définitions dynamiques,
les alias et les affectations ne sont pas résolus. Les fichiers candidats illisibles en UTF-8 ou dont la
syntaxe est incompatible avec le Python installé alimentent `omitted.unparsed`. Vérifier les omissions
avant de conclure à l'absence d'une définition. Le budget, les codes de retour et le journal JSONL
suivent les conventions de `context`.

### Triage compact

Depuis ce dossier, utiliser `python engine.py logs --compact` sur stdin ou
`python engine.py ci 123 --repo organisation/depot --compact` (gh, lecture Actions).
Chaque objet contient uniquement failed, cause et target_count (cibles distinctes).
Pour ci, la liste suit l’ordre des jobs en échec et failed reste vrai même si la
cause est inconnue. Le code de sortie reste 1 en cas d’échec, 0 pour logs sans
signal, 2 pour une erreur technique ou aucun job en échec sur ci. Relancer localement
sans l’option pour accéder aux extraits et aux cibles. Le volume lu reste identique.
