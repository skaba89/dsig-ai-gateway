# État de départ V5.1

Constaté le 31 décembre 2026 sur `main`, commit `fd8ecb2`.

| Version | État réel | Preuve |
|---|---|---|
| V4.8 | fusionnée | PR 238 à 245 et 258 |
| V4.9 | **campagne jamais réalisée**, éléments isolés seulement | aucun lot ni document V4.9 |
| V5.0 | fusionnée, score 75, 59 familles sur 60 | PR 259 à 273 |
| V5.1 | absente | aucun fichier |

Suite avant modification : 374 tests réussis, dont 3 ignorés, en 32 s sous Python 3.13.

| Fonction demandée | Avant V5.1 | Travail V5.1 |
|---|---|---|
| Dépendances Python | `pip-audit` en CI, compatibilité des versions | inventaire, avis MAL, admission, exposition |
| Identité MCP | registre et porte MCP V4.8 | provenance, noms proches, affiliation, classes |
| Installation | plan isolé `python install` | lecture d'archive, refus, laboratoire |
| Imports | lecture statique des skills V5.0, réutilisée | analyse à l'import, masquage, essai isolé |
| Authentification MCP | sessions isolées et audit de transport V4.8, réutilisés | garde d'autorisation, exposition |
| Quarantaine | statuts du registre MCP seulement | registre commun, transitions, dérive |
| Environnements Python | interpréteurs seulement | paquets installés, script PowerShell |
| Incidents | procédure pour les clés V5.0 | gravité, périmètre, preuves, plans |

Un défaut existant a été corrigé : une exception locale du registre MCP pouvait réadmettre un paquet malveillant.
