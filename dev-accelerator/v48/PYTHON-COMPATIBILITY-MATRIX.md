# Compatibilité Python (P13, P14, P16)

Source : champ `Requires-Python` de PyPI, relevé le 28 décembre 2026 dans [python-requirements.json](python-requirements.json).
Un OUI signifie « déclaré compatible par l'éditeur », pas « testé par DSIG ».

| Composant | 3.10 | 3.11 | 3.12 | 3.13 | 3.14 |
|---|---|---|---|---|---|
| Module Dev Accelerator (bibliothèque standard) | OUI, sans lecture de la configuration Codex | OUI | OUI | OUI | OUI |
| mcp-server-git 2026.12.25, mcp 2.4.1 | NON | OUI | OUI | OUI | OUI |
| mcp-server-time 2026.12.25 | NON | OUI | OUI | OUI | OUI |
| mcp-server-fetch 2026.12.25 | NON | NON | OUI | OUI | OUI |
| rpds-py 2026.12.2 (dépendance indirecte de mcp) | NON | NON | OUI | OUI | OUI |
| gitpython 3.2.1, pydantic 2.14.4, uv 0.14.0 | OUI | OUI | OUI | OUI | OUI |

Conséquences : imposer 3.11 partout serait faux. Un serveur MCP Git exige 3.11 et, avec les dernières dépendances
verrouillées, 3.12. Recommandation : `--python 3.12` dans la configuration du seul serveur concerné. Avec 3.10, une
configuration `config.toml` de Codex est signalée illisible, jamais considérée comme vide.

`python -m devsec.pycompat matrix` donne la table complète, `python -m devsec.pycompat doctor --root CHEMIN` le
diagnostic. Codes : interpreteur-absent, interpreteur-muet, version-incompatible, environnement-casse,
mauvais-environnement, paquet-obsolete, conflit-de-versions, configuration-incorrecte. Aucune modification.
