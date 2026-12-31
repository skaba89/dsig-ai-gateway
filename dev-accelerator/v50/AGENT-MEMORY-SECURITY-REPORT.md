# Mémoires d'assistants : ce qui est protégé, ce qui ne l'est pas

Emplacements lus dans les documentations officielles le 30 décembre 2026.

| Assistant | Projet | Compte | Non accessible |
|---|---|---|---|
| Claude Code | `CLAUDE.md` et `CLAUDE.local.md` de tout dossier, `.claude/rules/`, sous-agents, commandes, skills et leurs fichiers, réglages, `.mcp.json` | `~/.claude/CLAUDE.md`, `~/.claude/rules/`, `~/.claude/projects/*/memory/` | mémoires en ligne |
| Codex | `AGENTS.md`, `AGENTS.override.md`, `.agents/skills/`, `.codex/` | `~/.codex/AGENTS*.md`, `~/.codex/memories/` | mémoires en ligne |
| Cursor | `.cursor/rules/*.mdc` de tout dossier, `.cursorrules`, `AGENTS.md`, skills, crochets, MCP | `~/.cursor/hooks.json` | règles utilisateur, gardées dans l'application |

Claude Code lit `AGENTS.md` quand aucun `CLAUDE.md` n'existe : un changement d'`AGENTS.md` peut donc toucher les
trois assistants. La documentation de Cursor redirige désormais vers « Grok Build » ; noms et chemins peuvent changer.

## Vérifié par les tests

Changement non approuvé, contenu différent de l'approbation, fichier modifié entre-temps, deux applications en même
temps, interruption avant et après l'écriture, sauvegarde altérée, secret, lien symbolique, sortie du projet,
isolation entre deux projets.

## Limites

- **Un assistant qui a le droit d'écrire peut toujours modifier un fichier directement.** `verify` le détecte après
  coup, pour les fichiers déjà passés par cet outil ; il ne l'empêche pas. Une vraie barrière demande les permissions
  de l'assistant, un crochet ou la relecture de PR.
- La confirmation au terminal arrête un assistant sans terminal interactif, pas un programme qui en simule un.
- Un fichier importé par `@chemin` est signalé, pas ouvert : le relire à part.
- La détection d'instructions piégées repose sur des mots, en français et en anglais. Une formulation inconnue passe ;
  une phrase innocente peut être signalée. C'est une aide à la relecture.
- `CLAUDE.md` et les mémoires sont des consignes, pas une protection technique.
