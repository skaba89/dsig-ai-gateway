# Quarantaine et remplacement

[DEPENDENCY-QUARANTINE-REGISTRY.json](DEPENDENCY-QUARANTINE-REGISTRY.json) est la seule source des décisions.
[MALICIOUS-PACKAGE-REGISTRY.json](MALICIOUS-PACKAGE-REGISTRY.json) garde les faits lus, jamais une décision.

| Entrée | Statut | Action |
|---|---|---|
| metamask-mcp, okx-mcp, phantom-mcp, rabby-mcp | BLOCKED | aucune : absents des dépôts lus, ne pas installer |
| @agent-infra/mcp-server-commands, mcp-server-filesystem | QUARANTINED, toutes versions | absents ; ne pas introduire ([audit](CVE-2026-81735-AUDIT.md)) |

Règles appliquées par le code :

- le nom est comparé sans tenir compte de la casse ni de `-`, `_` et `.` ; une archive refusée l'est aussi sous un autre nom ;
- une autre version d'un paquet malveillant reste refusée ;
- un paquet malveillant ne peut pas être réapprouvé tant que son avis est publié ;
- une approbation exige une personne nommée, une version, une empreinte et une échéance ;
- lever un refus se fait par une PR sur le registre, au nom d'une personne ; `restrict` ne sait que durcir ;
- un registre absent, illisible ou invalide fait refuser les installations ;
- la CI refuse une PR qui supprime une entrée, réécrit son historique ou réduit ses versions ;
- une exception du registre MCP ne lève jamais une quarantaine.

La quarantaine est **logique** : elle refuse une admission. Elle ne supprime ni ne désinstalle rien.

```sh
python3 -B dev-accelerator/dsig.py quarantine report
python3 -B dev-accelerator/dsig.py quarantine add pypi/NOM --statut SUSPICIOUS --motif "…" --preuve URL --write
```

Pour remplacer une dépendance : garder le verrou et l'inventaire, choisir une alternative dont l'éditeur est vérifié,
régénérer le verrou avec empreintes, reconstruire un environnement neuf, rejouer les tests. Le retour arrière est le verrou
précédent, sauf s'il contient la version refusée.
