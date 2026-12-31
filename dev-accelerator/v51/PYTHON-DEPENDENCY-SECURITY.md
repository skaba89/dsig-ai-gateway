# Dépendances Python

| Besoin | Commande |
|---|---|
| Lister les dépendances déclarées | `dependencies inventory` |
| Les comparer à la quarantaine et aux avis | `dependencies audit --refresh --cache avis.json` |
| Bloquer si une dépendance est refusée | `dependencies verify` (code 1, ou 2 si un fichier reste illisible) |
| Chercher les quatre paquets signalés | `dependencies exposure` |

Lus sans rien exécuter : `requirements*.txt`, `pyproject.toml`, `poetry.lock`, `uv.lock`, `pylock.toml`, `Pipfile`, `Pipfile.lock`,
`setup.cfg`, commandes d'installation des workflows et des Dockerfile, serveurs MCP lancés par `uvx`, `pipx` ou `python -m`.

| Statut | Sens |
|---|---|
| MALVEILLANT | avis MAL publié sur cette version : bloquant |
| REFUSE | en quarantaine, ou autre version d'un paquet malveillant : bloquant |
| VULNERABLE | avis de vulnérabilité ; `pip-audit` reste la porte bloquante de la CI |
| APPROUVE | version, empreinte et personne inscrites au registre |
| SANS_AVIS | aucun avis connu : ce n'est pas une approbation |
| INCONNU | version libre, avis non lus ou périmés |

Pour être admise, une dépendance doit avoir une version exacte, une empreinte, une licence connue, une provenance, des
dépendances identifiées, un test et l'accord d'une personne. S'il manque un élément, la décision est A_REVOIR.

**Limites.** Une dépendance transitive n'est vue que dans un verrou. Les fichiers TOML exigent Python 3.11 ; en 3.10 ils
sont signalés illisibles. `--refresh` envoie à OSV des noms publics, jamais un nom local ni la composition du projet. Les
dépendances d'un index privé déclaré ne sont pas envoyées. Un `setup.py` ou un `environment.yml` qui déclare des dépendances
est signalé non lu.
