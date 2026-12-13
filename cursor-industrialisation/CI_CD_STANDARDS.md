# Standards CI/CD

Les workflows de `.github/workflows/` ne sont pas modifiés.

Modèles réutilisables, non branchés :

- `ci-cd/reusable-python.yml`
- `ci-cd/reusable-node.yml`
- `ci-cd/reusable-image.yml`

Chacun déclare `permissions: contents: read` et `workflow_call`. Les actions reprennent les versions déjà utilisées par ce dépôt : `actions/checkout@v7.0.1`, `actions/setup-python@v7.1.0`, `actions/setup-node@v7.2.0`.

Ces workflows n'ont pas été exécutés sur GitHub pendant cette campagne. Les adopter dans un produit reste une décision séparée. Le workflow d'image ne contient pas de `docker push`.
