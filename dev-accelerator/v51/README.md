# Dev Accelerator V5.1

Protection contre les paquets Python malveillants, les faux serveurs MCP et les installations à risque. Aucune dépendance
ni service ajouté. À lancer depuis la racine du dépôt : `python3 -B dev-accelerator/dsig.py …`, ou `dsig.ps1` sous Windows.

| Besoin | Commande | Détail |
|---|---|---|
| Savoir si un projet est touché | `dependencies exposure --root PROJET` | [avis MAL-2026](MAL-2026-22514-22517-AUDIT.md) |
| Vérifier les dépendances | `dependencies verify` | [dépendances](PYTHON-DEPENDENCY-SECURITY.md) |
| Vérifier un poste | `python inventory --utilisateur --resume` | [Windows](WINDOWS-POWERSHELL51-GUIDE.md) |
| Lire un paquet avant de l'installer | `packages inspect FICHIER` | [installation](INSTALL-TIME-SECURITY-POLICY.md) |
| Relire un plan d'installation | `dependencies plan requirements.txt` | idem |
| Voir le code exécuté à l'import | `python imports surface` | [import](PYTHON-IMPORT-SECURITY.md) |
| Vérifier l'éditeur d'un serveur MCP | `mcp identity verify` | [identité](MCP-IDENTITY-TRUST-POLICY.md) |
| Chercher un serveur MCP exposé | `mcp exposure` | [exposition](MCP-EXPOSURE-REPORT.md), [CVE-2026-81735](CVE-2026-81735-AUDIT.md) |
| Voir ou compléter la quarantaine | `quarantine list` | [quarantaine](DEPENDENCY-REMEDIATION-PLAN.md) |
| Réagir à un incident | `incidents assess --utilisateur` | [procédure](SUPPLY-CHAIN-INCIDENT-PLAYBOOK.md) |
| Rejouer les 80 familles | `qualify v51 --sortie preuves.json` | [qualification](FINAL99-V51-QUALIFICATION.md) |

Codes de sortie : 0 conforme, 1 constat bloquant, 2 contrôle impossible ou lecture incomplète.

**Aucune commande n'approuve à la place d'une personne**, n'installe, ne supprime, ne renouvelle un secret ni ne déploie.
