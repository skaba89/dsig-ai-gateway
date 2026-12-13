# Installation par worktree

Utiliser Python 3.10+ et Git avec le catalogue et les adaptateurs du lot skills présents.
Depuis la racine du worktree, contrôler les sources avant toute installation.
Arrêter les éditions concurrentes et utiliser un seul installateur à la fois.

| Action | Linux | Windows PowerShell 5.1 |
|---|---|---|
| Diagnostic | `python3 -B dev-accelerator/setup_dev.py doctor` | `.\dev-accelerator\doctor.ps1` |
| Prévisualisation | `sh dev-accelerator/install.sh --dry-run` | `.\dev-accelerator\install.ps1 --dry-run` |
| Installation | `sh dev-accelerator/install.sh` | `.\dev-accelerator\install.ps1` |
| Actualisation après revue Git | `sh dev-accelerator/update.sh` | `.\dev-accelerator\update.ps1` |
| Désinstallation | `sh dev-accelerator/uninstall.sh` | `.\dev-accelerator\uninstall.ps1` |
| Retour à la sauvegarde | `sh dev-accelerator/update.sh --rollback` | `.\dev-accelerator\update.ps1 --rollback` |

Chaque commande accepte `--audit` (inventaire et prévisualisation) ou `--dry-run` sans écriture.
Si PowerShell bloque un script, utiliser directement `py -3 -B dev-accelerator/setup_dev.py doctor`
ou remplacer doctor par install, update ou uninstall. Conserver la politique d'exécution locale.

L'installation crée AGENTS.md, CLAUDE.md, .cursor/rules/dsig.mdc et les skills sous
.agents (Codex et Cursor) et .claude. Vérifier la détection avant usage.
Un AGENTS.md, CLAUDE.md ou dsig.mdc déjà présent est conservé tel quel et signalé.
Pour un autre dépôt, ajouter `--target CHEMIN` : seules les skills sont installées, sans consignes Gateway.
Employer le même `--target` pour update, uninstall et rollback.
Ces fichiers locaux peuvent apparaître dans Git. Ajouter uniquement les sources suivies au commit.
Aucun téléchargement. Une skill de même nom, un lien ou une modification locale bloque l'opération.
Consulter le diff et préserver les éditions tierces dans un worktree distinct.

Le fichier dsig-dev-install.json du répertoire indiqué par `git rev-parse --absolute-git-dir`
conserve le contenu exact des deux derniers états gérés. Un rollback échange ces états,
y compris après désinstallation. Les dossiers vides restent sur disque. Après coupure brutale,
comparer manuellement avec la sauvegarde avant de relancer. La reprise automatique couvre les
exceptions ordinaires lorsque le disque reste accessible. Ne pas supprimer le worktree avant restauration.
