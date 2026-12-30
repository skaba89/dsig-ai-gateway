# Notes de version V5.0

## Ajouts

- Vérification des signatures GPG, Sigstore et Authenticode, avec une décision par version et par empreinte.
- Registre des clés de signature : une clé compromise ou révoquée ne peut plus être réactivée.
- Avis CVE lus chez trois sources, contradictions signalées.
- Audit des sessions Claude Code et Codex, en métadonnées seulement.
- Aperçu, approbation et retour arrière des fichiers d'instructions.
- Dossier de revue exigé pour chaque skill.
- Montants GNF exacts et rapprochement déterministe.

## Changements

- `dsig.py doctor` compte deux contrôles de plus.
- La CI de sécurité exige aussi 95 % de lignes et 90 % de branches sur `finance/`.

## Limites

- MCPHub Desktop (CVE-2026-161333) n'a **aucun correctif** : ne pas l'installer.
- Cursor et un poste Windows 11 réel ne sont pas testés.
- Les règles financières attendent la validation d'un responsable métier.
- Aucun skill n'est approuvé.

## Retour arrière

Annuler les commits de fusion dans l'ordre inverse. Aucune donnée ni base à restaurer.
