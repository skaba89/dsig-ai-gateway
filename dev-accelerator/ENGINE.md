# Recherche et diagnostic locaux

Depuis la racine d’un clone approuvé, avec Python 3.10+, Git et ripgrep, lancer les commandes suivantes. Le shell illustré est Bash. Sous Windows, employer Python en mode UTF-8 et garder le journal JSONL hors du dépôt.

```sh
python3 dev-accelerator/engine.py context OllamaClient --budget 4000 2>> "$HOME/dsig.jsonl"
python3 dev-accelerator/engine.py dashboard < "$HOME/dsig.jsonl"
python3 dev-accelerator/engine.py logs < build.log
python3 dev-accelerator/engine.py ci "$RUN_ID"
python3 dev-accelerator/engine.py test tests/unit/test_router.py
```

Le budget porte sur les octets UTF-8 des lignes complètes, références comprises. Recherche littérale, première occurrence de chaque texte après retrait des espaces périphériques. Aucun index persistant. Seuls README.md et certains fichiers texte suivis de 256 Kio maximum sous app, tests, scripts, docs, sdk et cockpit sont admissibles. Les liens, noms sensibles, caches et sorties générées usuelles sont filtrés. Les heuristiques ne détectent pas tous les secrets. Relire toute sortie avant réutilisation et conserver localement. Un résultat vide vaut 1, une erreur technique vaut 2.

Le tableau agrège par opération le temps écoulé en ms, les sorties de code zéro, les processus externes lancés directement et les octets produits par le moteur. Le journal compact sur stderr exclut requêtes et contenu. Isoler les diagnostics éventuels de pytest avant agrégation. Les tokens, coûts et la qualité fonctionnelle restent inconnus. Le temps porte sur le traitement après analyse des arguments.

Le mode ci nécessite gh authentifié en lecture Actions pour DSIG. Il lit les étapes échouées en mémoire et retourne un échec même après diagnostic. Les catégories sont des pistes à confronter à la première trace complète dans Actions. Le mode logs lit stdin et retourne 1 sur signal. Aucun résumé ne valide une CI. Choisir dans targets un fichier de test revu puis lancer test dans un environnement isolé avec les dépendances du projet. pytest conserve sa sortie et son statut. Rejouer ensuite les contrôles complets obligatoires.

## Choix techniques

Tree-sitter apporterait une sélection syntaxique des symboles homonymes mais impose des grammaires par langage. Serena MCP ajouterait un processus et des outils d’accès au dépôt. Aucune installation ni mesure comparative. Reconsidérer après mesure des ambiguïtés de recherche, revue des sources et limitation des droits.

Pour Ollama, privilégier les compteurs déterministes pour logs et classification. Pour documentation, extraction et préparation de contexte, tester ultérieurement sur corpus public avec vérification humaine des références et des omissions. Passer par POST /v1/chat avec le scope chat, limites et quotas existants, jamais directement par le client interne. Aucune requête, capacité réservée ou économie démontrée. La qualification locale reste ouverte.
