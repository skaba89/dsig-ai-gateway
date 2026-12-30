# État de départ, 30 décembre 2026

Base : `main` à `b722154`. 212 tests locaux réussis, 2 ignorés (Python 3.14, Linux).

## V4.8

| Composant | État |
|---|---|
| Registre MCP et avis, isolation des sessions, garde Git et worktrees, secrets, compatibilité Python | testé (#238 à #245) |
| Suite sous Python 3.10, Linux et Windows | **en erreur sur `main`** : #245 fusionnée avec trois contrôles rouges, corrigé par #258 |
| Couverture du laboratoire MCP | **en erreur sur `main`**, corrigée par #258 |
| Documents de clôture V4.8 (README, compatibilité, preuves, notes, GO/NO-GO) | absents |
| Cursor, poste Windows 11 réel | non testés |

## V4.9

Aucune branche, aucun commit, aucune PR. La campagne n'a pas été réalisée.

| Composant | État |
|---|---|
| MCP TypeScript Security Gate | partiel : le contrôle MCP V4.8 lit les paquets npm, l'avis GHSA-f897-62hf-6gxq n'est pas suivi |
| HTTP Request Size Guard | partiel : limite de taille dans la Gateway (réponse 413), rien dans le Dev Accelerator |
| JSON-RPC Batch Limit | absent |
| MCP Resource Protection | absent |
| MCP Availability Regression | absent |
| MCP Doctor | partiel : `dsig.py doctor` et `dsig.py mcp audit` |
| Human Approval Guard | partiel : confirmations des sessions, des mémoires et des skills, sans garde commune |
| Multi-Agent Workspace Isolation | couvert ailleurs : garde de worktree V4.8 et campagne du 18 décembre |
| SaaS Billing QA | absent |
| Breaking Changes Detector | partiel : contrat du SDK testé dans la CI, sans détecteur |

Le dépôt n'utilise aucun paquet `@modelcontextprotocol` : l'avis GHSA-f897-62hf-6gxq ne le touche pas aujourd'hui.

## Campagne du 18 décembre

| Composant | État |
|---|---|
| Registre d'exécution et idempotence | testé (#247) |
| Garde de processus | testé (#248) |
| Porte de revue | testé (#249) |
| Agents parallèles et contrôleur | testés (#250, #257) |

Ces fichiers ne figuraient pas dans `owners.json`.

## Constat sur la chaîne d'approvisionnement

33 références d'actions GitHub et plusieurs images Docker sont désignées par une étiquette, pas par une empreinte.
Signalé, non modifié.
