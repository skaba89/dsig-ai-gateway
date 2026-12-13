# DSIG AI Dev Accelerator — rapport GO / NO-GO du 13 décembre 2026

## Décision

| Objet | Décision | Raison |
|---|---|---|
| Couper les connecteurs claude.ai dans les dépôts de développement | **GO** | −16 203 tokens par appel minimal, soit 94 % du gain obtenu en coupant tous les MCP (−38 % de tokens sur les tâches, aucun échec sur 64 essais) |
| #96, module d'origine, **fusionnée dans `main` le 13 décembre à 07:30 UTC** | **NO-GO** : ne pas l'installer | défauts reproduits ci-dessous, et +5 % à +52 % de tokens |
| #99, module corrigé vers `main`, comme outil facultatif | **GO sous conditions** | tests verts sous Linux et Windows, surcoût supprimé |
| Module présenté comme optimiseur de tokens | **NO-GO** | aucun gain démontré |
| Déléguer la classification des échecs CI à Ollama | **NO-GO** | moins juste et plus lent que des règles |
| Production | sans objet | outil local, aucun service |

#96 a été fusionnée avant la publication de ce rapport. `main` contient donc les défauts d'origine jusqu'à la fusion de
#99 ou l'annulation de #96. Le module reste inactif tant que personne ne lance son installeur.

Conditions pour #99 :

1. Une relecture par une autre personne ou un autre agent : les corrections et ce rapport ont le même auteur.
2. Faire exécuter les tests de `dev-accelerator/` par la CI du dépôt. Aujourd'hui, seul le workflow de cette PR les lance, sur des révisions figées.
3. Un essai sur le poste Windows 11 et dans Cursor. Aucun des deux n'a été testé.

## Objectif de 30 à 50 %

Atteint en coupant les MCP, pas par le module. Quatre tâches réelles du dépôt (corriger un défaut, localiser une
méthode, diagnostiquer un échec CI, ajouter une option), 128 essais, succès décidé par des tests automatiques.

| Comparaison | Modèle | Paires | Tokens | IC 95 % | Durée |
|---|---|---|---|---|---|
| configuration actuelle → sans MCP | Haiku | 20 | −37,9 % | −40,7 à −36,3 | −22 % |
| configuration actuelle → sans MCP | Sonnet | 12 | −37,8 % | −39,3 à −35,5 | −16 % |
| sans MCP → avec module d'origine | Haiku | 20 | **+52,2 %** | +18,4 à +67,1 | +48 % |
| sans MCP → avec module d'origine | Sonnet | 12 | +5,2 % | +0,5 à +37,8 | +23 % |
| sans MCP → avec module corrigé | Sonnet | 16 | +1,4 % | −15,4 à +30,3 | +6 % |

Le banc coupe tous les MCP (`--strict-mcp-config`). Le réglage recommandé, limité aux connecteurs claude.ai, n'a été
mesuré que sur un appel minimal, pas sur les quatre tâches.

Le contexte fixe d'un appel minimal explique le gain : 41 524 tokens avec les connecteurs, 25 321 sans eux (Opus,
même écart de 16 203 sur les trois modèles). Les skills déjà installés hors module en représentent encore 10 800.

Le surcoût d'origine venait d'`AGENTS.md`, qui imposait à chaque tâche de lire `docs/OWNERSHIP.md` et d'inventorier
branches et worktrees.

## Défauts du module d'origine

Preuves : run [49079820947](https://github.com/skaba89/dsig-ai-gateway/actions/runs/49079820947) et `results/`.

| Défaut | Effet | Corrigé dans #99 |
|---|---|---|
| `context` exige ripgrep | plantage sous Linux et Windows | oui |
| Fichiers en CRLF | résultat vide, sans erreur | oui |
| Recherche limitée aux dossiers de la Gateway | 2 %, 6 % et 7 % des sources vues dans trois autres dépôts DSIG | oui |
| `ci` s'appuie sur `gh run view --log-failed` | aucun journal avec gh 2.46 | oui |
| Diagnostic réduit à `failure` | 15 causes justes sur 64 échecs réels, 0 panne réseau sur 13 | oui |
| `CLAUDE.md` ou `AGENTS.md` déjà présent | installation refusée | oui, fichier conservé |
| Tests absents de la CI du dépôt | PR vertes sans exécuter le module | non, condition 2 |

## Diagnostic CI et Ollama

64 échecs GitHub Actions réels. Les règles ont été écrites sur les 40 premiers ; les 24 suivants servent de contrôle.

| Méthode | Contrôle (24) | Conception (40) | Durée médiane |
|---|---|---|---|
| Règles | **21** | 40 | instantané |
| Toujours la cause la plus fréquente | 8 | 12 | instantané |
| qwen3:4b | 12 | 22 | 10 à 11 s |
| qwen3:1.7b | 7 | 8 | 4 à 5 s |
| Module d'origine | 4 | 11 | instantané |

Le moteur corrigé obtient 63/64 sur les journaux complets et réduit un journal moyen de 108 645 à 1 686 octets. Ce
score n'est plus indépendant : une règle a été ajoutée après lecture des erreurs du contrôle. Le résumé, la
documentation et l'extraction par Ollama n'ont pas été évalués.

## Windows

Sous Windows PowerShell 5.1.26100 (runner Windows Server 2025), dans un chemin avec espace et accent, les 16 contrôles
passent : audit et dry-run sans écriture, installation, idempotence, refus d'écraser une modification locale,
désinstallation, rollback, cohabitation avec un `CLAUDE.md`, installation dans un autre dépôt.

## Maturité du module corrigé : 51 / 100

Échelle de `docs/MATURITY.md`. Ce score est distinct de celui de la Gateway et ne le modifie pas.

| Chantier | Score | Ce qui manque |
|---|---|---|
| DEV01 Audit | 50 | inventaire du poste Windows |
| DEV02 Skills | 50 | chargement prouvé, utilité de chaque skill non mesurée |
| DEV03 Claude Code | 70 | usage prolongé |
| DEV04 Codex | 50 | chargement prouvé, aucun benchmark |
| DEV05 Cursor | 25 | jamais exécuté. Sa documentation renvoie désormais vers Grok Build |
| DEV06 Recherche | 50 | Tree-sitter non évalué. Serena écarté de l'embarqué : GPL-3.0 |
| DEV07 Token Optimizer | 50 | gain net non démontré, pas d'historique compact |
| DEV08 Mémoire | 25 | un journal Markdown, sans outil |
| DEV09 MCP | 50 | mesure faite, réglage laissé à l'utilisateur |
| DEV10 Orchestrateur | 40 | aucune détection de conflits entre branches |
| DEV11 CI | 70 | corpus d'un seul dépôt |
| DEV12 Ollama | 70 | une seule tâche évaluée, conclusion négative |
| DEV13 Dashboard | 25 | totaux en JSON, sans tokens des fournisseurs |
| DEV14 Installation | 70 | poste Windows 11 |
| DEV15 Qualification | 70 | relecture indépendante des corrections |

Total : 765 / 15 = 51.

## Limites

- Tâches courtes, toutes réussies dans toutes les configurations : le banc détecte une régression nette, pas une
  différence fine de qualité.
- Le gain MCP dépend du nombre de connecteurs du compte mesuré.
- Les tokens comptés incluent les lectures en cache, moins chères. Le prix est le tarif public indicatif, pas une facture.
- Le module corrigé n'a pas été mesuré sur Haiku, ni aucune configuration sur Codex ou Cursor.

## Retour arrière

- Connecteurs : retirer `disableClaudeAiConnectors` de `.claude/settings.local.json`.
- Installation : `uninstall.ps1` ou `uninstall.sh`, puis `update --rollback` pour revenir à l'état précédent.
- Dépôt : annuler le commit de fusion de #99, puis celui de #96 (`c187979`) pour retirer tout le module. Aucune base, aucun service ni aucun quota n'est concerné.
