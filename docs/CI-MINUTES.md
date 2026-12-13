# Minutes GitHub Actions

Le dépôt est public : les minutes sont gratuites. Passé en privé quelques minutes le 13 décembre 2026, il a vu tous ses
contrôles refusés pour facturation. Ces réglages limitent la durée des contrôles et préparent un éventuel retour en privé.
Estimation sur les 1 000 derniers runs (9 au 13 décembre) : environ **5 800 minutes facturables en 4,5 jours**.
Elle extrapole la moyenne des 10 derniers runs terminés de chaque workflow, minutes arrondies par tâche, Windows compté double.

| Workflow | Avant | Après |
|---|---|---|
| `model-bench` | PR | **manuel** |
| `d03-qwen-diagnostic` | PR | **manuel** |
| `dev-accelerator-qualification` | PR | **manuel** |
| `ovh-rehearsal` | PR touchant `app/**` ou `scripts/**` | PR touchant l'installation, le moteur ou le routeur ; manuel |
| `backup-restore` | PR touchant `scripts/**` | PR touchant la sauvegarde, la base ou Compose ; après fusion ; manuel |
| `release` | chaque push d'une PR va au bout | un nouveau push remplace le précédent |
| `ci`, `integration`, `rag-eval`, `doc-eval`, `dev-accelerator` | — | inchangés |

## Lancer un banc manuel

```bash
gh workflow run model-bench.yml --ref <branche>
gh workflow run ovh-rehearsal.yml --ref <branche>
```

Un lancement manuel teste la tête de la branche, pas sa fusion avec `main`, et n'apparaît pas dans les contrôles de la PR :
joindre le lien du run à la PR. À faire avant de fusionner un changement de modèle, de limite mémoire ou de banc.

## Pourquoi pas davantage

`scripts/review_gate.py` exige `ci` et `integration` sur la PR, puis `ci`, `integration` et `backup-restore` après fusion.
Il refuse aussi un contrôle ignoré : aucune tâche n'est donc désactivée par une condition `if`.
Supprimer la répétition après fusion serait le gain suivant, au prix d'un changement de cette règle.
