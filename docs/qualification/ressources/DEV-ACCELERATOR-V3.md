# Dev Accelerator V3 : constats et suite (R19 à R24)

Ce document regroupe les livrables demandés DEV-ACCELERATOR-V3, SKILLS-COMPATIBILITY et
MCP-SECURITY-REGISTER pour ne pas créer trois fichiers qui se recoupent. Il s'appuie sur
l'existant : [`dev-accelerator/`](../../../dev-accelerator/) (catalogue de 10 skills,
adaptateurs Claude/Codex/Cursor, garde, mémoire, voies parallèles) et
[`dev-accelerator-qualification/`](../../../dev-accelerator-qualification/). Aucun skill
n'est ajouté : le catalogue couvre déjà le besoin (règle « pas de doublon »).

## Versions vérifiées le 17 décembre 2026

| Outil | Installé (machine de l'audit) | Dernière version stable (source officielle) | Écart |
|---|---|---|---|
| Claude Code | 2.1.351 | 2.1.351 (registre npm `@anthropic-ai/claude-code`) | aucun |
| Codex CLI | 0.178.0 (démon), 0.177.x (paquets autonomes) | 0.178.0 (registre npm `@openai/codex`) | anciens paquets à retirer |
| Cursor | non installé sur cette machine | non vérifié | à mesurer sur le PC Windows (`disk_audit.ps1`) |

## Écart majeur : assistants installés sur le VPS de production

La règle de la campagne est « ne pas installer Claude Code, Codex, Cursor ou leurs caches
sur le VPS de production ». **Ce n'est pas le cas aujourd'hui** : plusieurs sessions
Claude Code et un démon Codex tournent sur le VPS, avec leurs binaires, caches, journaux
de session et de nombreux arbres de travail clonés. Mesuré le 17 décembre : environ
8,5 Gio pour les seuls binaires, caches et fichiers temporaires des assistants, auxquels
s'ajoutent les clones et arbres de travail (plus de 20 Gio, que l'audit n'attribue pas
à un assistant précis). Détail hors dépôt.

Proposition, à décider par DSIG car elle change la façon de travailler :

1. Nouveau travail de développement : sur le PC Windows ou dans des sessions cloud, pas
   sur le VPS.
2. Sur le VPS, uniquement l'exploitation (lecture, déploiement autorisé) par SSH.
3. Retrait progressif des arbres de travail de chaque projet par son propriétaire, après
   vérification que tout est poussé (`git status`, `git log @{u}..`).

## Compatibilité des skills (R19)

| Point | Claude Code | Codex | Cursor |
|---|---|---|---|
| Format du catalogue (`name`, `description` en en-tête) | natif (`.claude/skills/*/SKILL.md`) | natif (skills Codex, même en-tête) | règles `.cursor/rules/*.mdc` générées par l'adaptateur |
| Chargement depuis les répertoires autorisés seulement | `install.sh`/`install.ps1` écrivent dans le projet ou le profil | idem | idem |
| `context: fork` | **non utilisé** par le catalogue ; à qualifier skill par skill (les skills d'audit long comme `dsig-security` s'y prêtent) | sans objet | sans objet |
| PowerShell 5.1 | `install.ps1`, `doctor.ps1`, `windows_cycle.ps1` existent ; **jamais exécutés sur un vrai Windows 11** (G18) | idem | idem |

## Registre MCP et connecteurs (R23)

| Élément | Constat | Risque | Action proposée |
|---|---|---|---|
| Serveurs MCP locaux (Claude Code, portée utilisateur) | aucun | — | — |
| Serveurs MCP Codex (`config.toml`) | aucun | — | — |
| Connecteurs du compte claude.ai (courriel, documents, design, automatisation…) | disponibles dans les sessions lancées **sur le VPS** | un agent de production peut lire ou envoyer du courriel, écrire dans des outils tiers | désactiver pour les sessions d'exploitation tous les connecteurs inutiles ; aucune donnée client vers un connecteur |
| Crochets (hooks) Claude Code utilisateur | aucun | — | le garde déterministe G15 reste à brancher par DSIG |
| Permissions | aucune liste `allow`/`deny` utilisateur | décisions au cas par cas | liste `deny` minimale : `docker system prune*`, `docker volume prune*`, `docker compose down -v*`, `docker buildx history*` |

## Reprise sûre des agents (R22)

Règles à appliquer par tout agent qui reprend un travail (déjà en partie dans
`dev-accelerator/lanes.py` et `MEMORY.md`) :

1. comparer le SHA attendu au SHA réel de la branche (`git rev-parse`) avant d'agir ;
2. relire le journal des commandes déjà exécutées (fichier de preuve de la session)
   avant de relancer une opération non idempotente (déploiement, migration, envoi B2) ;
3. une opération d'exploitation du VPS à la fois (verrou), jamais deux bancs en même
   temps ;
4. ne jamais relancer `deploy.sh` d'une application tel quel : il purge le cache de
   construction de tout le serveur.

## Mesures (R24)

Les jetons consommés ne sont pas exposés par Claude Code ni par Codex de façon
exploitable par un script de ce dépôt sans accès aux journaux de facturation : la mesure
de G13 (−38 % sans MCP) reste la seule mesure publiée. Cursor : aucune donnée disponible.
Aucun chiffre de productivité n'est donc avancé dans ce lot.
