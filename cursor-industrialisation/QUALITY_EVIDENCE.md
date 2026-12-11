# Preuves qualité

Exécution locale du 11 décembre 2026, 22:40 heure de Paris.

## Commandes

```bash
ruff check cursor-industrialisation
PYTHONPATH=cursor-industrialisation/src python cursor-industrialisation/scripts/verify.py
```

`ruff` 0.17.6, la version épinglée par `app/requirements-dev.txt`, a terminé sans erreur sur `cursor-industrialisation`.

## Tests

`unittest` : **24 tests, 24 réussis, 0 échec**, en 0,037 s. Aucun test ne contacte le réseau, une base ou le VPS.

Couverture des contrôles : admission (ports, volumes, dépendances, `:latest`, capacité sans provenance, capacité mesurée), release (saut d'état, qualification, refus du statut déployé), dry-run, refus de la cible `ovh`, rollback de base non automatique, notifications simulées, documents (tenant, quota, antivirus, URL expirée), événements, portefeuille sans score, adaptateur Gateway, Compose, workflow, design, scan de secrets, refus de publication.

## Score

`evidence/score.json` : **87/100**.

Contrôles volontairement non réussis :

- `image_built_and_scanned` : Docker absent, image non construite.
- `github_actions_executed` : les workflows réutilisables ne sont pas dans `.github/workflows/` et n'ont pas été lancés.
- `trivy_executed` : aucun scan d'image.

## Hors périmètre vérifié

Aucun `ssh`, aucun déploiement, aucune publication GHCR, aucune modification de fichier préexistant du dépôt.
