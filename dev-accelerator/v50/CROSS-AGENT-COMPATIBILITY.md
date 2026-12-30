# Compatibilité

Les commandes ne dépendent d'aucun assistant : même programme, mêmes résultats.

| Fonction | Claude Code | Codex | Cursor |
|---|---|---|---|
| Binaire essayé | 2.1.358, Linux | 0.180.0, Linux | **absent, non testé** |
| Audit des sessions | essayé sur journaux réels | essayé sur journaux réels, format non documenté | non pris en charge |
| Garde des mémoires | `CLAUDE.md`, `.claude/` | `AGENTS.md` | `.cursor/rules`, sans essai dans l'application |
| Dossier de skill | preuve exigée par assistant | idem | idem |

La famille T50 n'est **pas validée** tant que Cursor n'est pas essayé.

| Système | État |
|---|---|
| Linux, Python 3.10 à 3.14 | testé en CI |
| Windows Server 2025, PowerShell 5.1, Python 3.10 à 3.14 | testé en CI |
| Poste Windows 11 réel sans droits administrateur | **non testé** |
| macOS | non testé, hors périmètre |
