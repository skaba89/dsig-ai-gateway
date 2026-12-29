# Exécution parallèle des lots approuvés

Depuis un contrôleur de confiance, importer `orchestrate` de `parallel_agents`.
Passer un plan au format de `owners.json` dans l'ordre des dépendances et un
dictionnaire associant chaque lot à la racine de son worktree Git dédié.
Le contrôleur doit réserver les fichiers et branches avant l'appel et conserver
cette réservation jusqu'à la fin. Exclure les lots de Claude Code.

Le contrôleur fournit deux fonctions sûres pour plusieurs threads.

- `authorize(job)` vérifie l'identité, la branche, les chemins et l'approbation
  de la commande. Seul le booléen True autorise le lancement.
- `run(job)` exécute une commande approuvée avec un délai maximal et renvoie
  son code de sortie. Utiliser job.root comme cwd sans changer le dossier du
  processus parent. Les erreurs et délais dépassés bloquent les descendants.
  Le contrôleur doit vérifier le diff avant de signaler la réussite.

Le nombre de tâches simultanées est limité par workers (2 par défaut).
Les dépendances ordonnent les tâches. Elles ne transfèrent aucun commit.
Le plan et les fonctions doivent provenir du contrôleur et rester immuables.
Le module ne fournit ni bac à sable, ni verrou entre plusieurs contrôleurs.

## Raccordement après intégration de S02 et S07

Dans run, réserver chaque exécution avec execute_once. Utiliser la portée
authentifiée, une clé stable de campagne par lot et des entrées JSON comprenant
la révision de départ, la commande approuvée et le périmètre. L'action appelle
run_guarded et lève une exception si le code est non nul ou si le diff sort du
périmètre. Une exception Completed, Conflict ou Unresolved exige une revue
du résultat avant toute reprise. Ne pas renouveler la clé automatiquement.
Les statuts success, failed, timeout, denied et blocked ne déclenchent
aucune publication. Seul un lot success débloque ses descendants.

Lancer les régressions depuis la racine du dépôt avec
`python -B -m unittest discover -s dev-accelerator -p test_parallel_agents.py`.
