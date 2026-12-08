# Rapport de qualification — campagne V03–V10 (2026-12-08)

## Périmètre réellement exécuté

| Environnement | Exécuté | Non exécuté |
|---|---|---|
| Poste de développement (Windows, Python 3.12.16) | tests unitaires, sécurité, SDK, ML, ruff, bandit, shellcheck | Docker (3,2 Go RAM libre : non lancé) |
| GitHub Actions (ubuntu-24.04, conteneurs jetables) | tout ce qui suit | — |
| **VPS OVH** | **rien** (aucun accès utilisé, consigne respectée) | audit, Ollama, Qwen3, déploiement, charge, restauration |

## Résultats de la CI sur le code combiné

Commit `32a4669` (branche `integration/v03-v10`), exécutions `ci` 48144626577 et
`integration` 48144626486, toutes au statut **success**.

| Job | Contenu | Résultat | Durée |
|---|---|---|---|
| lint + sast + unit | ruff, bandit (app + ml), pytest hors intégration, OpenAPI à jour | **100 passés**, 2 modules ignorés (ceux qui exigent PostgreSQL, exécutés dans le job d'intégration), 3 désélectionnés (OCR réel) | 31 s |
| postgres-valkey | PostgreSQL 17 + pgvector 1.0.0, Valkey 8.1.12, Tesseract 5.3.4 réels | **56 passés, 0 ignoré** (contrôle bloquant) | 66 s |
| ML (V07/V10) + image | tests ML, pip-audit, licences, build image ML | **14 passés, 0 ignoré** | 116 s |
| dependencies + licences + secrets | pip-audit strict, pip-licenses, gitleaks (historique complet) | succès | 46 s |
| compose + scripts + image | shellcheck, compose config (2 profils), aucune image flottante, build, **Trivy**, smoke conteneur non-root | succès | 56 s |

## Ce que ces tests prouvent

| Domaine | Preuve | Type de données |
|---|---|---|
| Isolation multi-tenant en base | 21 tests RLS sur PostgreSQL réel : lecture, écriture, déplacement de ligne, absence de contexte, FK composites, clés illisibles, audit immuable | synthétiques |
| File de travaux | 22 cas sur Valkey réel : priorité/FIFO, idempotence, déduplication, retries, DLQ, baux, annulation, expiration, quotas, 4 workers concurrents sans double livraison | synthétiques |
| OCR | Tesseract réel : PNG et PDF scanné (≥ 80 % des mots, confiance > 60), bombes zip/images, macros, PDF chiffrés | **documents générés**, pas de vrais scans DSIG |
| RAG | ingestion, isolation (y compris dans le prompt envoyé au modèle), citations avec page, refus sans source sans appel modèle | embedding lexical **de test**, modèle de chat **simulé** |
| ML | prévision ≥ référence naïve, classifieurs > référence majoritaire, anomalies injectées retrouvées, optimum CP-SAT vérifié à la main | **synthétiques** — aucune valeur métier |
| Sécurité | 7 routes découvertes automatiquement : 401 sans clé, 403 sans scope ; pas d'écho, pas de CORS, rien dans les logs ; Trivy | — |

## Défauts trouvés et corrigés pendant la campagne

1. Préflight V0.1 bloquant (seuil 8 Gio > RAM disponible du VPS) — corrigé.
2. `mem_limit` Ollama 6 Go > RAM disponible — ramené à 3 Go configurable.
3. Passerelle en root — passée en UID non privilégié.
4. FIFO non garanti à milliseconde égale dans la file (révélé par Valkey réel, invisible sur fakeredis) — compteur atomique.
5. CVE HIGH/CRITICAL corrigeables (OpenSSL, zstd) dans l'image de base — révélées par Trivy, correctifs Debian appliqués.
6. Faux positifs traités sans affaiblir les règles : gitleaks (empreinte exacte), scipy (exclusion nominative justifiée).

## Non qualifié (à faire, par ordre de priorité)

1. Disponibilité réelle d'Ollama et de `qwen3:0.6b` sur le VPS ; latence mesurée (`scripts/14-qualification.sh`).
2. `qwen3:1.7b` (conditionné à ≥ 4 Gio disponibles).
3. Profil Enterprise sur un environnement isolé de même gabarit ; test de **restauration** PostgreSQL.
4. Charge progressive (environnement isolé uniquement).
5. BGE-M3 : RAM et pertinence sur un corpus DSIG réel annoté.
6. OCR sur vrais documents DSIG ; OCR asynchrone des gros fichiers (stockage V05.2).
7. ML sur données client réelles avec validation métier.

## Commandes à exécuter par l'exploitant sur le VPS (après autorisation)

```bash
git clone https://github.com/skaba89/dsig-ai-gateway && cd dsig-ai-gateway   # ou git pull
bash scripts/00-audit-vps.sh > audit-$(date +%F).txt 2>&1       # lecture seule
bash scripts/10-backup.sh                                       # avant toute modification
bash scripts/02-infrastructure.sh && bash scripts/03-models.sh
bash scripts/04-gateway.sh && bash scripts/14-qualification.sh  # produit state/qualification-*.json
```
