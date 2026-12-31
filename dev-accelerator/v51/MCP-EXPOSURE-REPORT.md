# Exposition réseau MCP

`mcp exposure` lit les configurations d'assistants, les fichiers Compose, Dockerfile, Caddyfile et nginx. Il ne sonde
aucun port et ne contacte aucune machine.

| Refusé | À vérifier |
|---|---|
| port ouvert sans adresse d'écoute imposée | serveur local sans authentification |
| port Docker publié ailleurs que sur 127.0.0.1 | serveur MCP derrière un reverse proxy |
| réseau de l'hôte, conteneur privilégié, accès au démon Docker | outils d'exécution ou d'écriture accessibles par le réseau |
| serveur distant sans TLS, secret dans l'URL ou les arguments | image à l'écoute sur toutes ses interfaces |

Un fichier Compose dont la syntaxe n'est pas reconnue (ancre, héritage, tout sur une ligne) est signalé non analysé et le
rapport n'est pas conforme.

## Résultats du 31 décembre 2026

| Dépôt | Fichiers lus | Serveurs MCP déclarés | Constats |
|---|---|---|---|
| Gateway | 7 | 0 | 0 |
| FODIF | 4 | 0 | 0 |

**Non vérifié** : ports réellement ouverts sur les serveurs OVH et Contabo, pare-feu, configurations des postes. Ce rapport
ne permet pas de dire que la production n'expose aucun serveur MCP.
