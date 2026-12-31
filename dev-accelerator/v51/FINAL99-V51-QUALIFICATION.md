# Qualification V5.1

Preuves : [TEST-EVIDENCE-V51.json](TEST-EVIDENCE-V51.json). Décisions : [GO-NO-GO-V51.md](GO-NO-GO-V51.md).

**Score : 73 sur 100.** FINAL99 n'est pas atteint : aucune personne n'a relu le code, aucun assistant réel ni poste
Windows réel n'a été essayé.

## Mesures

| Mesure | Résultat |
|---|---|
| CI des neuf PR | 23 contrôles sur 23 verts pour chacune, sur le commit `1ac0869` pour PR-09 |
| Tests du module | 584 en CI, 3 ignorés sous Linux, 4 sous Windows ; Python 3.10 à 3.14 |
| 80 familles, Linux | 78 PASS, 1 SKIP, 1 NOT_TESTED (CI) |
| 80 familles, Windows | 76 PASS, 2 SKIP, 2 NOT_TESTED (CI) |
| Couverture des treize modules | 96 à 100 %, lignes et branches cumulées, laboratoire réel compris ; seuils de 95 % et 90 % respectés |
| Régression V4.8, V5.0 et montants GNF | aucune |

La plupart des familles utilisent des données fictives ; la preuve l'indique pour chacune.

**Un résultat non obtenu n'est pas compté comme réussi.** T79 (assistants réels) reste NOT_TESTED, et T30
(laboratoire `pip`) l'est aussi sous Windows. T80 est SKIP, car quelques tests ne valent que pour l'autre système. Sous Linux, T78 ne
prouve que le lanceur : le script PowerShell 5.1 est exécuté par la CI Windows.

## Relecture

Deux agents, sans accès au raisonnement de l'auteur, ont relu le code en trois passes. Ils ont trouvé 22 défauts à la
première, dont deux critiques, puis dix à la deuxième, dont certains introduits par les corrections, puis dix à la dernière.
Tous sont corrigés, avec un test quand le cas s'y prête. **Les corrections de la dernière passe n'ont été rejouées que par
l'auteur**, avec les scripts des relecteurs.

## Limites connues

- Le crochet arrête l'erreur, pas une commande volontairement déguisée (script, alias, variable d'environnement).
- L'analyse statique refuse aussi quelques paquets courants et légitimes. Elle ne remplace pas une décision humaine.
- Les signatures des attestations de provenance ne sont pas revérifiées : le registre est cru.
- Une dépendance transitive n'est vue que dans un verrou ou un environnement installé.
- Seules les déclarations MCP sont lues. Aucun port n'est sondé.
- `wsl docker …` n'est pas analysé.
- La limitation de débit est testée, mais pas l'éviction des adresses les plus anciennes.

## Score par chantier

70 : testé en CI. 85 : qualifié dans l'environnement cible. 95 : relu par une personne indépendante.

| Chantier | Poids | Avant | Après | Ce qui manque |
|---|---|---|---|---|
| Paquets malveillants | 15 | 0 | 75 | usage dans la CI d'un projet |
| Faux serveurs MCP | 15 | 0 | 70 | premier serveur approuvé par une personne |
| Installation | 15 | 0 | 75 | crochet essayé dans un assistant réel |
| Imports Python | 15 | 0 | 75 | moins de faux positifs |
| Authentification et exposition MCP | 15 | 0 | 70 | serveur MCP réel protégé |
| Quarantaine | 10 | 0 | 75 | première décision humaine |
| Environnements Python | 5 | 0 | 70 | poste Windows 11 réel |
| Incidents | 10 | 0 | 70 | exercice avec l'équipe |
| **Total** | 100 | **0** | **73** | |

Ces notes sont une estimation de l'auteur d'après l'échelle ci-dessus, pas une mesure.
