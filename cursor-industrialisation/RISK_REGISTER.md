# Registre des risques

| Id | Risque | État |
|---|---|---|
| R1 | La base API est épinglée. Le Dockerfile frontend ne l'est pas, car cette image n'a pas été construite. | Partiellement fermé pour l'API. |
| R2 | Trivy 0.77.0 a vu 56 vulnérabilités hautes dans Debian 13.8, 0 critique. L'image locale n'est pas publiée et ne tourne pas en production. | Ouvert. Aucun correctif de base n'est appliqué ici. |
| R3 | Les workflows réutilisables ne sont pas branchés et n'ont pas tourné sur GitHub. | Ouvert. |
| R4 | La capacité du VPS n'est pas connue de ce paquet. Un manifeste sans mesure Codex reste `unverified`. | Accepté jusqu'à l'intégration. |
| R5 | Certaines images tierces ne peuvent pas tourner non-root sans adaptation. Le template le déclare, il ne le prouve pas. | Ouvert. |
| R6 | Le cockpit ne montre que des fixtures. Le présenter comme un état de production serait faux. | Contrôlé par le refus des sources live. |
| R7 | Une fusion de cette branche ne déploie rien, mais un opérateur pourrait appliquer le Compose d'exemple. | Le Compose utilise `example.invalid` et n'est pas lancé. |
| R8 | Conflit de fichiers avec Codex si un prochain changement sort de `cursor-industrialisation/`. | Évité sur cette branche. |

Dépenses supplémentaires : 0. Modification de production : aucune.
