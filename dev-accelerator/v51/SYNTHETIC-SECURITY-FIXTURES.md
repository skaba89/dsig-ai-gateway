# Jeux d'essai synthétiques

Les paquets, dépôts, comptes et jetons d'essai sont fabriqués par le code au moment du test, puis effacés. Aucune archive
n'est stockée ni publiée.

| Jeu | Fabriqué par | Effet maximal |
|---|---|---|
| Wheels et archives sources | `devsec/install_lab.py` (`wheel`, `sdist`) | écrire un marqueur dans un dossier temporaire |
| Archives piégées (chemins, liens, bombe) | `test_devsec_install.py` | aucun : lues en mémoire |
| Modules à l'import | `test_devsec_import_guard.py` | aucun effet hors d'un processus jetable |
| Avis et registres | `test_devsec_quarantine.py`, `test_devsec_pydeps.py` | aucun |
| Serveurs et jetons MCP | `test_devsec_mcp_auth.py` | serveur sur 127.0.0.1, clé de test sans valeur |
| Environnements Python | `test_devsec_py_inventory.py` | aucun |
| Incident complet | `incidents exercise` | aucun : dossier temporaire |

Les noms des quatre paquets malveillants n'apparaissent que dans des textes à analyser. Aucune distribution exécutable ne
les porte.
