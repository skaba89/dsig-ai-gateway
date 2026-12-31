# Dev Accelerator V5.0

Six contrôles en lecture seule par défaut, sans dépendance ni service. À lancer depuis la racine du dépôt
(`python3 -B dev-accelerator/dsig.py …`, ou `dsig.ps1` sous Windows).

| Besoin | Commande | Détail |
|---|---|---|
| Voir les mises à jour, chercher un logiciel | `updates inventory`, `updates detect NOM` | [signatures](UPDATE-SIGNATURE-SECURITY.md) |
| Vérifier un paquet avant installation | `updates verify` | idem |
| Contrôler les clés de signature | `keys verify`, `keys audit` | [révocation](SIGNING-KEY-REVOCATION-POLICY.md), [incident](SIGNING-KEY-INCIDENT-PLAYBOOK.md) |
| Lire ou rafraîchir les avis CVE | `advisories show`, `advisories refresh` | [CVE-2026-161333](CVE-2026-161333-AUDIT.md) |
| Relire les sessions d'assistants | `agents sessions audit` | [sessions](AGENT-SESSION-AUDIT.md) |
| Changer un fichier d'instructions | `agents memory preview` | [mémoires](AGENT-MEMORY-CHANGE-POLICY.md) |
| Examiner un skill | `skills review`, `skills qualify` | [dossier de revue](SKILL-EVIDENCE-GATE.md) |
| Rapprocher des montants | `finance test`, `finance reconcile` | [montants](FINANCIAL-DECIMAL-GNF-CONTRACT.md), [règles](FINANCIAL-RECONCILIATION-RULES.md) |
| Rejouer les 60 familles | `qualify --sortie preuves.json` | [qualification](FINAL99-V50-QUALIFICATION.md) |

Codes de sortie : 0 réussi, 1 constat bloquant, 2 contrôle impossible ou mauvais usage, 3 refus de Git.

**Aucune commande n'approuve à la place d'une personne**, n'installe et ne déploie.
