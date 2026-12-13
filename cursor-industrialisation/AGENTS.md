# AGENTS.md — campagne Cursor C01–C20

Ce répertoire appartient à Cursor. Il ne décrit pas le comportement de production de la passerelle.

## Périmètre

- Ajouter des contrats, templates, scripts et tests sous `cursor-industrialisation/`.
- Ne pas modifier `app/`, `ml/`, `sdk/`, `.github/workflows/`, `scripts/` à la racine, ni les branches `codex/*`.
- Ne pas ouvrir de session SSH, ne pas viser le VPS, ne pas déployer, ne pas publier d'image.
- Ne pas abaisser un seuil de `ruff`, de pytest ou de qualification de la passerelle.
- Ne pas attribuer de score à un SaaS sans preuve mesurée.

## Vérification

```bash
PYTHONPATH=cursor-industrialisation/src python cursor-industrialisation/scripts/verify.py
ruff check cursor-industrialisation
```

Une release au statut `qualified` ne devient pas `deployed` dans ce paquet.
