# Standard de sécurité de la chaîne

Contrôles livrés :

- `scan.scan_tree` refuse les en-têtes de clé privée, les identifiants AKIA, les jetons `ghp_` et `xox`, et les affectations de secret en clair.
- `templates/security/gitleaks.toml` et `templates/security/workflow-permissions.yml` fixent le modèle : lecture seule du dépôt.
- Les Dockerfiles de référence n'utilisent pas `:latest` et déclarent un utilisateur non-root.
- `plan_image_build(..., publish=True)` lève une erreur. Même `allow_publish=True` ne publie pas pendant cette campagne.
- Trivy 0.77.0 a analysé l'image locale le 11 décembre 2026 à 22:58 (heure de Paris). Résultat mesuré : 0 critique, 56 hautes, 89 moyennes, 90 basses, 17 inconnues. Ce décompte concerne les paquets Debian de la base. L'image n'est pas déployée.

Non exécuté, et donc non compté comme fait : génération SBOM, signature cosign, exécution de gitleaks dans GitHub Actions, exécution du workflow réutilisable. Les outils prévus restent gratuits. Aucun service payant n'est ajouté.

Les workflows existants de la passerelle ne sont pas affaiblis.
