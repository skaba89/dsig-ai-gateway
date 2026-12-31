# Reprise après une dépendance compromise

| Étape | Condition pour passer à la suite |
|---|---|
| Geler les installations et la CI des projets touchés | liste des projets établie par `incidents assess` |
| Repartir d'un poste ou d'une image saine | l'ancien est conservé comme preuve |
| Revenir au dernier verrou antérieur | date d'installation connue, empreintes vérifiées |
| Installer avec empreintes et wheels seulement | `dependencies plan` sans REFUSE |
| Reconstruire les artefacts produits depuis cette date | nouvelles empreintes publiées |
| Rejouer les tests de sécurité et métier | tout est vert, montants GNF compris |
| Remettre en service | accord d'une personne |

Pendant le gel, les services déjà en production continuent s'ils ne contiennent pas la version refusée. Les services de
production ne dépendent pas du Dev Accelerator : l'arrêter ne coupe rien.

Les durées de reprise n'ont pas été mesurées. Un exercice réel, sur un projet pilote, reste à faire.
