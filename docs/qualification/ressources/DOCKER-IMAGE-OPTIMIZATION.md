# Images Docker légères (R07 à R12, R25)

État au 17 décembre 2026 sur `main` (`fe1ecf6`). Rien n'est modifié dans `app/` par
cette PR : `app/**` appartient à la fondation (voir [OWNERSHIP](../../OWNERSHIP.md)).
Les changements ci-dessous sont proposés comme PR séparées.

## Déjà en place

| Exigence | Où | État |
|---|---|---|
| Utilisateur non-root | `app/Dockerfile` (`USER 10001:10001`) | fait |
| Outils de construction retirés du runtime | `pip` supprimé après installation | fait |
| SBOM CycloneDX | `release.yml` (Trivy 0.77.0) | fait |
| Trivy HIGH/CRITICAL | `release.yml`, `ci.yml` | fait |
| Signature et attestation cosign par empreinte | `release.yml` (cosign v3.1.6) | fait, clé jetable en essai (G24) |
| Publication GHCR par empreinte | `release.yml` | prête, jamais déclenchée |

## Écarts et propositions

| # | Écart | Proposition | Gain attendu | Risque |
|---|---|---|---|---|
| R09 | `app/.dockerignore` absent : tout `app/` part dans le contexte de construction | ajouter `.dockerignore` (`**/__pycache__`, `*.pyc`, `.venv`, `.pytest_cache`, `tests`) | contexte plus petit ; image identique car `COPY` est déjà ciblé | nul |
| R07 | image de base par étiquette (`python:3.12-slim`) | épingler `python:3.12-slim@sha256:…`, mise à jour par Dependabot | reproductibilité | faible |
| R08 | Tesseract et langues dans l'image principale | garder (OCR V05 en ligne) ; une image `-ocr` séparée n'a d'intérêt que si plusieurs SaaS partagent un service OCR | ~150 Mo par image sans OCR | moyen : contrat OCR |
| R10 | couches non partagées entre SaaS | aligner les images Python des SaaS sur une même base épinglée : les couches de base ne sont stockées qu'une fois | dépend des dépôts SaaS | autres dépôts, accord requis |
| R11 | constructions sur le VPS | construire en CI (`release.yml`), le VPS ne fait que `pull` par empreinte | supprime le cache de construction du VPS | aucun si la procédure de livraison est suivie |
| R12 | pas de rétention GHCR | garder les 10 dernières versions signées + toute version déployée ; supprimer les images non étiquetées de plus de 30 jours (action GitHub officielle, en `dry-run` d'abord) | coût GHCR nul pour un dépôt public | faible |
| R25 | pas de rotation des journaux Docker au niveau du démon | ajouter `logging: {driver: json-file, options: {max-size: "10m", max-file: "3"}}` dans **chaque** compose, application par application | borne chaque conteneur à 30 Mo | nul ; ne pas modifier `daemon.json` (tous les SaaS) |

## Image Ollama

L'image officielle `ollama/ollama` embarque les bibliothèques GPU (CUDA, ROCm) : plus de
8 Go décompressés pour un usage **CPU seul**. Piste R15, à qualifier sur runner avant
tout changement : image construite à partir du binaire CPU officiel, même version,
signée et scannée. Ne rien changer sur le VPS sans banc de non-régression (latence,
exactitude, OOM).

## Non-régression exigée pour chaque PR d'image

1. CI complète verte (unitaires, intégration PostgreSQL/Valkey, Trivy, SBOM).
2. Diff de contenu : `docker run --rm --entrypoint sh <img> -c 'pip list'` avant/après.
3. Taille mesurée avant/après (`docker image inspect -f '{{.Size}}'`).
4. Aucune montée de version majeure non justifiée : la PR Dependabot Python 3.12 → 3.15
   (#120) est **en échec** et ne doit pas être fusionnée en l'état.
