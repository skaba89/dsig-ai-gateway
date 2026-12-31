# Dépendance compromise : que faire

1. **Ne rien désinstaller, ne pas lancer Python, ne pas éteindre.** Couper le réseau du poste.
2. Prévenir le responsable sécurité depuis un autre appareil.
3. Mesurer : `incidents assess --utilisateur`.
4. Garder les preuves : `incidents preserve DOSSIER_NEUF`.
5. Lire le plan : `incidents plan --utilisateur`. Chaque action demande l'accord d'une personne.

Si Python du poste est suspect, faire l'étape 3 avec `python-env.ps1` ([guide](WINDOWS-POWERSHELL51-GUIDE.md)) ou depuis
un poste sain.

| Gravité | Situation | Délai conseillé |
|---|---|---|
| CRITICAL | version malveillante installée avec des secrets à portée, ou trace de persistance | immédiat |
| HIGH | version malveillante installée, ou installation impossible à exclure | dans l'heure |
| MEDIUM | déclarée et non installée, ou paquet refusé installé | dans la journée |
| LOW | nom présent dans une autre version, ou lecture incomplète | dans la semaine |
| INFORMATIONAL | rien trouvé dans le périmètre lu | aucune action |

Une lecture incomplète ne fait jamais baisser la gravité. Les délais sont une proposition, à valider par le responsable.

Contenir, puis [évaluer les secrets](SECRET-EXPOSURE-ASSESSMENT.md), puis [reconstruire](BUSINESS-CONTINUITY-PLAN.md).
Exercice sans risque, sur un compte et un paquet fictifs : `incidents exercise`.
