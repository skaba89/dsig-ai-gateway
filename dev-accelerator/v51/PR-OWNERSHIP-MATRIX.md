# Propriété des fichiers

Source : [owners.json](../owners.json), contrôlée par la CI. Un fichier n'a qu'un propriétaire.

| PR | Branche | Contenu | Base |
|---|---|---|---|
| PR-06 | `feature/devacc-v51-quarantine-registry` | avis et registre de quarantaine | `main` |
| PR-01 | `feature/devacc-v51-malicious-package-guard` | dépendances Python | PR-06 |
| PR-02 | `feature/devacc-v51-mcp-impersonation-guard` | identité MCP | PR-06 |
| PR-05 | `feature/devacc-v51-mcp-auth-exposure` | authentification et exposition MCP | PR-06 |
| PR-04 | `feature/devacc-v51-python-import-security` | imports | PR-01 |
| PR-03 | `feature/devacc-v51-install-time-guard` | archives, installation, crochet | PR-04 |
| PR-07 | `feature/devacc-v51-python-environment-inventory` | environnements Python | PR-04 |
| PR-08 | `feature/devacc-v51-supply-chain-incident-response` | incidents | PR-07 |
| PR-09 | `feature/devacc-v51-integration` | commandes, CI, qualification | toutes |

Ordre de fusion : 06, 01, 02, 05, 04, 03, 07, 08, 09. **Fusionner par « merge commit », pas par « squash »** : les PR
suivantes contiennent les commits des précédentes.

Seule PR-09 modifie `dsig.py` et le reste de la CI. Les fichiers antérieurs touchés ailleurs :

| Fichier | PR | Changement |
|---|---|---|
| `devsec/advisories.py` | PR-06 | cinq adresses de lecture ajoutées à la liste fermée |
| `devsec/mcpgate.py` | PR-06 | la quarantaine l'emporte sur toute exception |
| `devsec/configs.py`, `devsec/sessions.py` | PR-06 | commande en liste ; adresse et commande ensemble refusées |
| `devsec/hook.py`, `devsec/pycompat.py` | PR-03 | dépendance en quarantaine refusée |
