# Industrialisation Cursor C01–C20

Socle local des futurs déploiements DSIG, ajouté dans [skaba89/dsig-ai-gateway](https://github.com/skaba89/dsig-ai-gateway) sans modifier les fichiers maintenus par Codex.

Branche : `cursor/industrialisation-c01-c20-41b8`, créée depuis `main` (`77fde30`, fusion de la PR #87).

```bash
PYTHONPATH=cursor-industrialisation/src python cursor-industrialisation/scripts/verify.py
PYTHONPATH=cursor-industrialisation/src python cursor-industrialisation/scripts/dsig_admit.py \
  cursor-industrialisation/contracts/examples/gestion-scolaire.manifest.json
```

Le mode par défaut est le dry-run local. Aucune cible OVH n'est acceptée. Aucune image n'est publiée.

PyYAML 6 est utilisé pour lire les templates. Il est déjà disponible dans l'environnement de vérification. Il n'est pas ajouté aux dépendances d'exécution de la passerelle.
