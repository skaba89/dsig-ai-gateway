# Décisions V5.1

| Sujet | Décision |
|---|---|
| Malicious Package Guard | GO pour les développeurs |
| MCP Impersonation Guard | GO ; aucun serveur n'est approuvé à ce jour |
| Install-Time Guard | GO pour l'inspection ; crochet à essayer d'abord sur un poste |
| Python Import Security | GO comme aide à la relecture, **NO-GO comme porte automatique** |
| MCP Authentication and Exposure | GO pour l'audit ; NO-GO pour la garde devant un vrai serveur, non essayée |
| Quarantine Registry | GO |
| Python Environment Inventory | GO |
| Supply Chain Incident Response | GO pour l'évaluation ; exercice à faire avec l'équipe |
| MAL-2026-22514, 22515, 22516, 22517 | audits terminés : avis confirmés, rien trouvé dans le périmètre lu |
| CVE-2026-81735 | audit terminé : confirmée, rien trouvé ; première version npm corrigée UNVERIFIED |
| Claude Code, Codex, Cursor | NO-GO : le crochet n'a été déclenché par aucun assistant réel |
| Windows PowerShell 5.1 | GO en CI, poste réel à essayer |
| Linux | GO |
| Non-régression V4.8, V5.0, montants GNF | GO |
| V4.9 | sans objet : campagne jamais réalisée |
| PR prêtes pour relecture | GO |
| Intégration dans les projets DSIG | NO-GO sans campagne séparée |
| Production OVH | NO-GO |
| Production Contabo | NO-GO |

Le périmètre lu se limite à `dsig-ai-gateway`, `fodif_gestion` et au conteneur de la campagne. **Aucun poste de l'équipe
ni serveur n'a été vérifié.**

## Actions restantes

1. Lancer `python inventory --utilisateur --resume` puis `incidents assess --utilisateur` sur chaque poste.
2. Relire et fusionner les PR dans [l'ordre indiqué](PR-OWNERSHIP-MATRIX.md).
3. Essayer le crochet avec [les trois assistants](CROSS-AGENT-COMPATIBILITY.md).
4. Approuver ou refuser les premiers serveurs MCP.
5. Faire l'exercice d'incident avec l'équipe.
