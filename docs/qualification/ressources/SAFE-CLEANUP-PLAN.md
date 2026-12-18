# Plan de nettoyage sûr (R03, R04, R06)

Méthode publique. L'inventaire réel du VPS et la liste exacte des objets restent **hors
du dépôt** (dépôt public) : ils sont produits sur le serveur dans `state/`.

## Outils (lecture seule)

| Outil | Rôle |
|---|---|
| `scripts/qualification/disk_audit.sh` | inventaire Ubuntu (df, inodes, Docker, volumes, journaux, caches, worktrees, fichiers supprimés encore ouverts) en `nice -n19` / `ionice -c3` |
| `scripts/qualification/disk_audit.ps1` | même inventaire sur le PC Windows 11 (PowerShell 5.1) et, avec `-VpsHost`, sur le VPS par SSH |
| `scripts/qualification/cleanup_plan.py` | classe images, volumes et cache ; liste exacte ; gain estimé ; **aucun mode « appliquer »** |

`disk_audit.sh` n'appelle jamais `docker buildx history` : sur Docker 29.1.3 cette
commande a fait planter `dockerd` et redémarrer toute la production (incident du
14 décembre 2026). Un inventaire complet dure environ 9 minutes en priorité minimale.

## Catégories

| Catégorie | Règle |
|---|---|
| CONSERVER | image d'un conteneur en marche ; version N-1 la plus récente de chaque dépôt en service (retour arrière) |
| CANDIDAT | image non référencée, re-téléchargeable ou reconstructible depuis git/GHCR |
| EXTERNALISER | cache de construction : construire sur les runners GitHub (R11) |
| ARCHIVER | preuves, rapports et sauvegardes anciennes : vers B2 après vérification d'empreinte |
| INTERDIT | étiquette `rollback-*`, tout volume orphelin pouvant contenir des données (PostgreSQL, objets, modèles), volume anonyme |
| INCONNU | image ou volume d'un conteneur arrêté, fichier d'une autre session : enquête d'abord |

Aucun volume n'est jamais classé CANDIDAT par l'outil. Un volume anonyme orphelin
contient souvent un répertoire PostgreSQL complet (`PG_VERSION`, `base/`) : seule une
décision écrite du propriétaire de l'application permet de le supprimer, après
export vérifié.

## Procédure d'exécution (après accord explicite, objet par objet)

1. Inventaire : `disk_audit.sh --out state/disk-audit-<date>`.
2. Plan : `cleanup_plan.py collect --out state/plan.json` puis `plan state/plan.json --md state/plan.md`.
3. Analyse d'impact par application (consigne DSIG) : conteneurs, compose, scripts de
   déploiement et de retour arrière qui citent l'objet ; résultat présenté par projet.
4. Contrôles avant : santé HTTP de chaque application, `docker ps`, mémoire, disque.
5. Suppression **ciblée** : `docker image rm <ref>` une par une ; jamais `prune`,
   jamais `compose down -v`, jamais `rm -rf` non ciblé.
6. Contrôles après, et mesure réelle du gain (`df`, `docker system df`) : seul ce
   chiffre est publié comme « gain obtenu ».

## Interdits (rappel)

`docker system prune -a`, `docker volume prune`, `docker builder prune` global (le
script `deploy.sh` d'une application le fait : ne pas exécuter cette ligne),
`docker compose down -v`, suppression de `pg_wal`, `VACUUM FULL` sans calcul de
l'espace temporaire, modification de `/etc/docker/daemon.json` sans analyse de tous
les SaaS, suppression de la seule sauvegarde locale valide.
