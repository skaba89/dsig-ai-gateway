# Preuves qualité

Exécution locale du 11 décembre 2026, 22:40 heure de Paris.

## Commandes

```bash
ruff check cursor-industrialisation
PYTHONPATH=cursor-industrialisation/src python cursor-industrialisation/scripts/verify.py
```

`ruff` 0.17.6, la version épinglée par `app/requirements-dev.txt`, a terminé sans erreur sur `cursor-industrialisation`.

## Tests

`unittest` : **24 tests, 24 réussis, 0 échec**, en 0,040 s. Aucun test ne contacte le réseau, une base ou le VPS.

Couverture des contrôles : admission (ports, volumes, dépendances, `:latest`, capacité sans provenance, capacité mesurée), release (saut d'état, qualification, refus du statut déployé), dry-run, refus de la cible `ovh`, rollback de base non automatique, notifications simulées, documents (tenant, quota, antivirus, URL expirée), événements, portefeuille sans score, adaptateur Gateway, Compose, workflow, design, scan de secrets, refus de publication.

## CI du dépôt

Sur le commit `b748be7`, les 7 contrôles GitHub de la pull request #91 se sont terminés avec succès entre 22:42 et 22:43 (heure de Paris). Cette CI est celle du dépôt. Elle n'exécute pas `ci-cd/reusable-python.yml`.

## Image et Trivy

`python cursor-industrialisation/scripts/dsig_image_build.py`, le 11 décembre 2026 à 22:58 (heure de Paris) :

- image `dsig-reference-api:local`
- identifiant `sha256:59178feddee314cb39b4f03f945b94dd73b28f769ea461da31bc71dd17922342`
- taille 119 439 026 octets
- Trivy 0.77.0 : 0 critique, 56 hautes, 89 moyennes, 90 basses, 17 inconnues
- `repo_digests` vide, `published` faux

Le rapport brut d'environ 1,3 Mio n'est pas versionné. Le résumé mesuré est `evidence/trivy-summary.json`.

## Score

`evidence/score.json` est produit par `scripts/verify.py`. Après cette construction, la grille vaut **94/100**. Le contrôle `github_actions_executed` reste en échec.

## Hors périmètre vérifié

Aucun `ssh`, aucun déploiement, aucune publication GHCR, aucune modification de fichier préexistant du dépôt.
