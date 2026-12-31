# DSIG AI Dev Accelerator

Extension facultative du dépôt Gateway. Pour une évaluation locale, réunir les quatre lots revus dans un worktree de validation sans secret. Utiliser Python 3.12, Git et ripgrep depuis la racine. Aucune modification du serveur ou du routeur n'est nécessaire.

| Lot | Périmètre exclusif sous dev-accelerator | Dépendances d'usage |
|---|---|---|
| skills | catalogue, adapters, ASSISTANTS, test_skills | aucune |
| engine | engine, ENGINE, test_engine | gh en lecture Actions pour ci seulement |
| ops | scripts shell et PowerShell, setup_dev, test_setup, INSTALL | skills avant installation |
| control | README, MEMORY, JOURNAL, memory, test_memory, owners, lanes, test_lanes, guard, test_guard, delivery, test_delivery, benchmark, results | engine pour les mesures, tous les lots pour la qualification |

La [matrice exhaustive](owners.json) complète docs/OWNERSHIP.md. Toute extension de périmètre demande une revue préalable. Les lots sont développables indépendamment, donc needs est vide. Ajouter dans needs les lots dont les commits doivent être ancêtres de la base avant revue, dans un ordre topologique.

## Utilisation

Contrôles de sécurité, sessions, mémoires, skills et montants : voir [V5.0](v50/README.md).
Paquets malveillants, serveurs MCP, installations et incidents : voir [V5.1](v51/README.md).

Consulter [les assistants et MCP](ASSISTANTS.md), [l'installation et le rollback](INSTALL.md) et [le moteur](ENGINE.md) dans leurs lots respectifs. Commencer sans installation.

```sh
python3 -B -m unittest discover -s dev-accelerator
python3 dev-accelerator/setup_dev.py doctor
python3 dev-accelerator/engine.py context QuotaExceeded --budget 1200
python3 dev-accelerator/benchmark.py
```

Ne pas ajouter les copies installées au commit. Désinstaller avant revue. En cas de conflit, conserver les modifications locales et comparer avec la sauvegarde du worktree. Pour retirer le module après désinstallation, proposer une PR de revert limitée aux commits du module. Aucun changement de base de données.

## Coordination

Depuis le worktree control, avec les branches locales de la campagne et leur base commune, exécuter par exemple les commandes suivantes.

```sh
python3 dev-accelerator/lanes.py start engine
python3 dev-accelerator/lanes.py review engine
python3 dev-accelerator/lanes.py conflicts branche-a branche-b branche-c
```

Conflicts simule la fusion de chaque paire de branches sans toucher aux fichiers (Git 2.38 ou plus). Il liste les
fichiers en conflit et ceux modifiés des deux côtés, et rend 1 si un conflit existe. Lancer `git fetch` avant.

Start crée le dossier frère engine ou affiche l'état du travail interrompu. Il ne réinitialise rien. Review exige la bonne branche, une base à jour, les dépendances, un état propre et un diff non vide limité aux fichiers attribués. La base est origin/main ; utiliser --base pour choisir une autre référence locale vérifiée. Après publication par API, comparer les arbres Git avant de contrôler une copie locale car les identifiants de commits peuvent différer.

Les worktrees isolent les fichiers de travail et partagent les références Git. Chaque agent doit rester dans son répertoire. Cette vérification ne constitue pas un bac à sable de sécurité. Exiger une revue humaine des diffs, les tests du module, les contrôles du dépôt et la CI verte avant toute décision. Aucune fusion par cet outil.

## Garde-fou avant PR

```sh
git fetch
python3 dev-accelerator/guard.py --avec origin/autre-branche
```

Guard lit les lignes ajoutées depuis la base, sans modèle ni réseau, et ne modifie rien. Il rend 1 si un point est
bloquant : clé ou jeton, fichier de secrets, action GitHub sans version exacte, script distant exécuté sans lecture,
marqueur de conflit, fichier de plus de 1 Mo, conflit réel avec une branche citée. Les points à justifier (test ignoré
ou supprimé, échec toléré, règle désactivée, image latest, branche en retard) sont à expliquer dans la PR. Il indique
aussi les propriétaires concernés selon docs/OWNERSHIP.md. Il complète gitleaks, les tests et la revue, sans les remplacer.

## Tableau de bord de livraison

```sh
python3 dev-accelerator/delivery.py --since 2026-12-01
```

Le tableau mesure le délai médian de fusion des PR créées depuis la date incluse et la réussite initiale
des workflows de ces PR. Il requiert GitHub CLI authentifié avec lecture des PR et des exécutions Actions.
Le paramètre `--repo propriétaire/nom` choisit le dépôt GitHub. Les compteurs Claude Code et Codex restent
ceux du dossier local. Coûts, quotas fournisseurs et consommation Cursor restent à `null`.

Une observation de CI correspond à une PR et un identifiant de workflow. Le premier numéro d'exécution de
chaque couple est retenu, quel que soit le nom de branche. En cas de relance, le tableau demande la
[première tentative](https://docs.github.com/en/rest/actions/workflow-runs#get-a-workflow-run-attempt).
Une erreur de lecture interrompt la commande. Aucune relance n'est déclenchée.

- `total` compte les premiers passages avec conclusion success, failure ou timed_out.
  `taux` vaut `reussis / total`, ou `null` si le dénominateur est nul.
- `sans_conclusion_exploitable` compte les premiers passages annulés, en cours ou non mesurables.
  Une réussite ultérieure ne les remplace pas.
- `executions_sans_lien` compte les exécutions sans PR unique ou sans identifiant de workflow.
  Si ce compteur est positif, le taux reste inconnu et les compteurs ne couvrent que les liens exploitables.
- Au plafond de 1 000 PR ou exécutions, `tronque` vaut vrai et les champs de CI valent `null`.
  Les chiffres des PR concernent alors uniquement les PR récupérées. Réduire la période avec `--since`.

## Mémoire

```sh
python3 dev-accelerator/memory.py check
python3 dev-accelerator/memory.py add "Décision prise" --preuves '#123, `chemin/fichier.py`' --pourquoi "Raison en une ligne"
```

Check signale les décisions actives dont un fichier ou un commit de preuve a disparu, les entrées sans preuve et les
lignes ressemblant à un secret. Il ne vérifie pas les numéros de PR, ni les commits dans un clone partiel. Les tests du
module l'exécutent.

## Qualification

Lire [les décisions en vigueur](MEMORY.md) et [le journal initial](JOURNAL-2026-12-13.md). Le tableau de bord opérationnel utilise les événements de engine.py. Le complément de qualité fonctionnelle figure dans [les observations du benchmark](results.json). Répéter sur une base propre et conserver les résultats hors des dossiers indexés.
