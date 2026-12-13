# Assistants et permissions

Le catalogue UTF-8 associe chaque nom au contenu complet de son SKILL.md.
Modifier uniquement cette source puis actualiser les copies par l'installateur.
Les modèles du dossier adapters sont destinés à la racine du projet.
Avant activation, relire les instructions héritées et vérifier les collisions,
y compris les skills de même nom au niveau utilisateur.

| Client observé sous Linux | Instructions projet | Dossier contenant chaque skill | Validation locale restante |
|---|---|---|---|
| Claude Code 2.1.346 | [CLAUDE.md](https://code.claude.com/docs/en/memory) importe AGENTS.md | [.claude/skills](https://code.claude.com/docs/en/skills) | vérifier les imports dans /memory puis /dsig-review |
| Codex CLI 0.177.4 | [AGENTS.md](https://developers.openai.com/codex/guides/agents-md/) et instructions du dossier cible | [.agents/skills](https://developers.openai.com/codex/skills/) | vérifier la sélection de $dsig-review dans une nouvelle session |
| Cursor absent | [règle MDC](https://cursor.com/docs/context/rules) limitée au module | [.agents/skills](https://cursor.com/docs/context/skills) partagé avec Codex | relever la version et vérifier la règle et la découverte sur le poste |

Les pages Cursor redirigent vers docs.grok.com. Confirmer le support du dossier
partagé dans la version installée avant usage. Tester dans un worktree sans
données sensibles avec un client approuvé. Les tests de format hors ligne
ne démontrent ni chargement effectif ni application des permissions.

## Audit MCP

Au commit cc363bf, aucun serveur déclaré dans les configurations projet
.mcp.json, .cursor/mcp.json ou .codex/config.toml. Les serveurs utilisateur
et administrateur restent hors périmètre. Aucun serveur ajouté ou démarré.
La recherche locale avec rg et Git couvre le besoin de base. Serena reste
en évaluation pour les références sémantiques entre fichiers. Comparer les
résultats sur un corpus public avant de demander une activation.

Avant toute activation, vérifier l'éditeur et la provenance du paquet,
figer version et empreinte vérifiée, documenter responsable et révocation.
Exiger une copie filtrée en lecture seule, sans accès réseau, secrets ou
environnement hérité, et limiter les outils à la lecture des symboles.
Refuser l'activation si ces restrictions ne sont pas garanties.
Pour [Cursor MCP](https://cursor.com/docs/context/mcp), contrôler la liste des
outils actifs sur le poste et garder la confirmation manuelle.

## Coût fixe des connecteurs

Mesure du 13 décembre 2026 avec Claude Code 2.1.346, tokens d'entrée d'un appel minimal (Opus) :
41 524 avec les connecteurs claude.ai du compte, 25 321 sans eux, soit 16 203 de moins à chaque appel.
Le module en ajoute environ 600. Pour un dépôt de développement qui n'utilise pas ces connecteurs,
créer `.claude/settings.local.json` (non versionné) avec le réglage officiel
[disableClaudeAiConnectors](https://code.claude.com/docs/en/mcp) :

```json
{ "disableClaudeAiConnectors": true }
```

Ce réglage est un choix personnel. L'installeur ne le modifie jamais.
Cursor lit aussi `.claude/skills` et `.codex/skills` : ne pas copier les skills dans `.cursor/skills`.
Serena : application sous GPL-3.0-or-later (fichier LICENSE du dépôt amont, lu le 13 décembre 2026), donc outil externe facultatif, jamais embarqué ici.
