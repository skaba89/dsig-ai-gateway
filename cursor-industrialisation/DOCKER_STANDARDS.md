# Standards Docker

`templates/compose/saas-stack.compose.yaml` est un modèle. Il n'est appliqué à aucune pile active.

Le modèle prévoit : healthchecks, `mem_limit`, `cpus`, réseau `private` interne, réseau `edge` pour Caddy seulement, volumes nommés, utilisateur numérique, `restart: unless-stopped`, secret monté depuis un fichier non versionné, rotation `json-file` de 10 Mio, et `depends_on` conditionné par le healthcheck.

`templates/docker/Dockerfile.api` est multi-stage, installe les dépendances dans un préfixe, puis passe à l'utilisateur `app` (uid 10001). Le frontend de référence utilise `nginxinc/nginx-unprivileged`.

Les images de base ne sont pas épinglées par digest. Aucune image n'a été construite : Docker n'est pas disponible dans cet environnement, et la publication est refusée par `plan_image_build`.

Chaîne prévue, non exécutée : GitHub Actions, tests, build, scan Trivy, SBOM Syft, attestation, tag immuable égal au SHA Git, registre GHCR. `scripts/dsig_image_plan.py` imprime le plan et ne publie pas.
