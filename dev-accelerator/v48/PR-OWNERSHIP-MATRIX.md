# Propriété des fichiers, campagne V4.8

La liste exacte des fichiers est dans [owners.json](../owners.json), contrôlée par `test_lanes.py`. Un fichier n'a
qu'un lot. Agent responsable de tous les lots : Claude Code. Codex et Cursor n'ont exécuté aucun lot.

| PR | Lot (`owners.json`) | Branche | Dépend de | Workflow possédé |
|---|---|---|---|---|
| PR-03 | redaction | feature/devacc-v48-secret-redaction | main | aucun |
| PR-01 | git-credential-guard | feature/devacc-v48-git-credential-guard | PR-03 | aucun |
| PR-02 | mcp-security-gate | feature/devacc-v48-mcp-security-gate | PR-03 | dev-accelerator-mcp-gate.yml |
| PR-04 | python-compatibility | feature/devacc-v48-python-compatibility | PR-03 | aucun |
| PR-05 | session-isolation | feature/devacc-v48-session-isolation | PR-03 | aucun |
| PR-06 | git-regression | feature/devacc-v48-git-regression | PR-03 | aucun |
| PR-07 | dependency-inventory | feature/devacc-v48-dependency-inventory | PR-03 | aucun |
| PR-08 | cross-agent-qualification | feature/devacc-v48-cross-agent-qualification | les sept autres | dev-accelerator-security.yml |

PR-03 porte la fondation : masquage, versions, découverte des configurations et cette matrice. Les autres branches
en partent, et toutes les PR visent `main`. Tant que PR-03 n'est pas fusionnée, leur diff affiche aussi la fondation.
Aucune PR n'est donc empilée sur une branche de travail, ce qui évite une fusion dans la mauvaise base (cas de #102).

Ordre d'intégration : PR-03, puis PR-01, PR-02, PR-04, PR-05, PR-06 et PR-07 dans n'importe quel ordre, puis PR-08.

Interdits à tous les lots : `app/`, `ml/`, `compose*.yaml`, `scripts/`, `deploy/` et les workflows existants.
Seule exception : PR-06 corrige `lanes.py` et `test_lanes.py`, dont les erreurs Git s'affichaient sans masquage.
