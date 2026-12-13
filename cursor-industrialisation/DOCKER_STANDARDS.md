# Standards Docker

`templates/compose/saas-stack.compose.yaml` est un modèle. Il n'est appliqué à aucune pile active.

Le modèle prévoit : healthchecks, `mem_limit`, `cpus`, réseau `private` interne, réseau `edge` pour Caddy seulement, volumes nommés, utilisateur numérique, `restart: unless-stopped`, secret monté depuis un fichier non versionné, rotation `json-file` de 10 Mio, et `depends_on` conditionné par le healthcheck.

`templates/docker/Dockerfile.api` est multi-stage, installe les dépendances dans un préfixe, puis passe à l'utilisateur `app` (uid 10001). La base `python:3.12-slim` est épinglée au digest mesuré le 11 décembre 2026 à 22:58 (heure de Paris) : `sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016`. Le frontend de référence utilise `nginxinc/nginx-unprivileged` et n'a pas été construit.

Construction locale, non publiée, de la fixture `templates/docker/fixture` :

- tag local `dsig-reference-api:local`
- identifiant `sha256:59178feddee314cb39b4f03f945b94dd73b28f769ea461da31bc71dd17922342`
- taille 119 439 026 octets
- `repo_digests` vide : aucun push

`scripts/dsig_image_build.py` refait cette construction et refuse `--publish`. Aucune image n'a été envoyée à GHCR.

Chaîne encore non exécutée sur GitHub : le workflow réutilisable n'est pas branché dans `.github/workflows/`. SBOM Syft et attestation ne sont pas produits.
