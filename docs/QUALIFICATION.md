# Complément V21 (2026-12-09)

| Exécution | Résultat |
|---|---|
| PR #31 `integration` | 67 passés, 0 ignoré, dont 4 V21 : documents/audit isolés par tenant via l'API, RLS seule bloquante |
| PR #31 `ci` | unitaires, contrat SDK, TypeScript bout en bout, Playwright 3/3 (13 écrans branchés) |
| PR #32 `ci` | licences npm : 0 problème (cockpit 75 paquets, SDK 23) |
| `rag-eval` 48231583485 | BGE-M3 rappel@3 0,972 / MRR@5 0,959 ; qwen3:1.7b 6/6 cité, 4/4 refus ; pic 1 831 Mio / 2 048, 0 OOM (`docs/RAG-EVAL.md`) |

VPS : toujours rien exécuté par cette campagne.

---

# Rapport de qualification — campagne V11–V20 (2026-12-09)

Commit `7c1b6db` (`integration/v11-v20`). **VPS OVH : rien exécuté** (aucun accès utilisé).

| Exécution | Job | Résultat |
|---|---|---|
| `ci` 48199039760 | lint + sast + unit | **196 passés**, 4 modules ignorés (PostgreSQL/Valkey requis, exécutés dans `integration`) |
| | SDK Python + TypeScript | Python **33 passés** (politique de réessai, contrat contre l'application réelle, adaptateurs V16) ; TypeScript **10/10, 0 ignoré** dont le bout en bout contre la passerelle |
| | cockpit | Playwright **3/3** (navigateur → BFF → passerelle ; clé absente de toutes les réponses) ; captures des 13 écrans en artefact |
| | ML (V07/V10) | 14 passés |
| | compose + scripts + image | shellcheck, compose (3 overlays), Trivy, SBOM, **promtool/amtool + tests d'alertes** |
| `integration` 48199039856 | PostgreSQL/pgvector + Valkey + Tesseract réels | **63 passés, 0 ignoré** (quotas concurrents, rétention, chaîne de migrations) |
| `backup-restore` 48199039754 | sauvegarde chiffrée, archive altérée refusée (empreinte et age), restauration isolée | **PASS, RTO 1,7 s** (runner, données synthétiques) |
| `ovh-rehearsal` 48191091618 | installation Ultra-Lite réelle sur runner, `OLLAMA_MEM_LIMIT=2g` | mécanique PASS ; inférence 0.6B 10/16, **1.7B 14/16**, pic 1 830 Mio, 0 OOM ; verdict global NO-GO (fonctionnel PARTIAL) |
| `release` (PR #27) | images, Trivy, SBOM, signature + vérification cosign (registre jetable), clé étrangère refusée | PASS |

Défauts trouvés et corrigés pendant la campagne : double tête Alembic après fusion
V12/V13 (CI rouge → PR #23 + test de chaîne) ; empreinte de sauvegarde
invérifiable (toute restauration aurait échoué → PR #20) ; réserve mémoire
sous-dimensionnée au regard de l'OOM du VPS (→ 3 Gio, PR #25) ; options cosign v3
(détecté en PR, avant toute publication) ; catalogue absent → 500 dans le cockpit.

Synthétique ≠ métier : toutes les données de test sont synthétiques ; aucune
mesure n'a été faite sur des données ou une charge de client réel.

---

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
