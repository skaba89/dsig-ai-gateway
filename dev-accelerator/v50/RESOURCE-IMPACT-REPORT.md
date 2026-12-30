# Ressources

| Mesure (serveur Linux, Python 3.14) | Valeur |
|---|---|
| Durée d'une commande courante | 0,45 à 0,57 s |
| Mémoire maximale d'une commande courante | 29 Mio |
| Audit de 20 sessions réelles | 10 à 18 s, 8 790 et 15 645 actions |
| Code et documents ajoutés | environ 0,25 Mio |
| Dépendances d'exécution ajoutées | 0 |
| Services, conteneurs, tâches permanentes ajoutés | 0 |

Aucun modèle d'IA n'est appelé. Seul `advisories refresh` utilise le réseau. L'effet sur la CI est une hausse du temps
de test ; il n'a pas été mesuré séparément.

## Inventaire logiciel

V5.0 n'ajoute aucun paquet : [SECURITY-SBOM.cdx.json](../v48/SECURITY-SBOM.cdx.json) reste valable. Aucune licence
nouvelle. `gpg`, `cosign` et PowerShell sont appelés s'ils existent, jamais installés.
