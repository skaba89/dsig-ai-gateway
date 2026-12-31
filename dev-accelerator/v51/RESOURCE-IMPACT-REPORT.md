# Ressources

Mesuré le 31 décembre 2026 dans un conteneur Linux à 4 processeurs, Python 3.13.

| Commande | Durée | Mémoire maximale |
|---|---|---|
| `quarantine verify` | 0,28 s | 29 Mio |
| `mcp exposure` | 0,24 s | 30 Mio |
| `incidents exercise` | 0,37 s | 31 Mio |
| `dependencies audit` | 0,25 s | 30 Mio |
| `python inventory --utilisateur` | 0,32 s | 31 Mio |
| `python imports surface` | 0,69 s | 34 Mio |

| Ajout | Valeur |
|---|---|
| Code des modules | environ 0,20 Mo |
| Dépendances d'exécution | 0 |
| Services, conteneurs, tâches permanentes | 0 |
| Licences nouvelles | 0 |

Le réseau ne sert qu'avec `refresh` ou `--refresh`. Aucun modèle d'IA n'est appelé. L'effet sur les postes Windows n'a pas
été mesuré.

**Inventaire logiciel** : V5.1 n'ajoute aucun paquet, donc [le SBOM V4.8](../v48/SECURITY-SBOM.cdx.json) reste valable et
n'est pas recopié.
