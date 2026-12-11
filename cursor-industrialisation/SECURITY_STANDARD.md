# Standard de sécurité de la chaîne

Contrôles livrés :

- `scan.scan_tree` refuse les en-têtes de clé privée, les identifiants AKIA, les jetons `ghp_` et `xox`, et les affectations de secret en clair.
- `templates/security/gitleaks.toml` et `templates/security/workflow-permissions.yml` fixent le modèle : lecture seule du dépôt.
- Les Dockerfiles de référence n'utilisent pas `:latest` et déclarent un utilisateur non-root.
- `plan_image_build(..., publish=True)` lève une erreur. Même `allow_publish=True` ne publie pas pendant cette campagne.

Non exécuté, et donc non compté comme fait : scan Trivy d'une image, génération SBOM, signature cosign, exécution de gitleaks dans GitHub Actions. Les outils prévus sont gratuits (gitleaks, Trivy, Syft). Aucun service payant n'est ajouté.

Les workflows existants de la passerelle ne sont pas affaiblis.
