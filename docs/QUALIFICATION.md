# Qualification réelle sur le VPS OVH (2026-12-09)

Aucune mesure n'a été refaite sur le VPS depuis. Les mesures sur runner du 13 décembre sont dans
[la campagne G01–G30](CAMPAIGN-G01-G30.md).

Premières mesures sur l'environnement cible (6 vCPU, 11 671 Mio, **sans swap**).
Deux sources, distinguées ci-dessous : la campagne V11–V20 (scripts du dépôt) et
les tests manuels de l'exploitant (campagne Q01–Q08). **Qualification technique
uniquement** : aucune donnée ni validation métier.

## A. Campagne V11–V20 — version qualifiée `b8dee3c` (`integration/v11-v20`)

Répertoire `~/dsig-ai-gateway-v20`, `.env` : `OLLAMA_MEM_LIMIT=2g`,
`AI_MODEL=qwen3:1.7b`. Ollama **0.40.21 figé** (image `sha256:8079c3b9ed3c`),
modèle `qwen3:1.7b` (`8f68893c685c`, 1,4 Go). Clé de qualification de scope `chat`
seul, fichier 0600, jamais affichée.

| Étape (`scripts/24-ovh-qualification.sh`) | Heure (UTC) | Résultat |
|---|---|---|
| Étape 1 lecture seule : audit, instantané SaaS, budget | 04:48 | **GO** : 5 903 Mio disponibles / 5 760 requis (marge 143 Mio) |
| Étape 2 : budget | 04:58 | **GO** : 6 005 / 5 760 (marge 245 Mio) |
| Sauvegarde | 04:58 | PASS (archive locale **non chiffrée**, 80 Kio, jamais exportée) |
| Installation + readiness réelle | 05:00 | **PASS** : `ready`, Ollama ok, modèle ok, clés ok |
| Garde-fou mémoire (simulation) | 05:00 | PASS : 5 516 Mio disponibles, PSI 0,01 |
| Inférence et sécurité HTTP | 05:03 | **invalides** : conteneurs arrêtés en cours de mesure par une autre intervention sur le même projet Compose |
| Non-régression SaaS (présence et état des conteneurs) | 05:03 | PASS |

Mesure reprise dans une fenêtre dédiée (`state/inference-20261209T051127Z.json`),
services IA arrêtés ensuite :

| Mesure via la passerelle FastAPI authentifiée | Résultat |
|---|---|
| Cas fonctionnels qwen3:1.7b (8 cas × 3) | **21/24** : calcul 6/6, traduction 3/3, extraction date 3/3, extraction montant 3/3, sentiment 3/3, oui/non 3/3, **capitale 0/3** |
| Latence | min 0,52 s, médiane **3,1 s**, max 11,73 s |
| Pic mémoire | Ollama **1 879 Mio** (limite 2 048), passerelle 73 Mio |
| Mémoire minimale disponible | 3 996 Mio (réserve 3 072), 78 échantillons |
| OOM noyau | **0** |
| Sécurité HTTP (`05-security.sh`) | **8/8 PASS** : 401 sans clé et avec clé invalide, 413 au-delà de la limite, OpenAPI non exposée, Ollama non publié, passerelle sur 127.0.0.1 seulement, non root, `keys.json` en 0600 |

Verdict du script : **NO-GO** (fonctionnel PARTIAL 21/24). Le seuil n'est pas
abaissé. Le seul cas en échec est une question de connaissance sans source :
conforme à la règle « aucune question de connaissance sans RAG ».

## B. Tests manuels de l'exploitant (Q01–Q08) — ancienne installation Ultra-Lite V0.1

Ne portent **pas** sur la version du dépôt ; résultats déclarés par l'exploitant.

| Test | Résultat |
|---|---|
| Première inférence qwen3:0.6b (Ollama depuis le conteneur passerelle) | réussie : 37,37 s, 38 → 96 tokens, 3,14 tokens/s, réponse cohérente en français ; pic mémoire non mesuré |
| qwen3:0.6b, 1 vCPU | 5/5 inférences techniques ; latence moyenne 16,12 s (max 21,30) ; 7,73 tokens/s ; ≥ 4,67 Gio disponibles ; 0 OOM |
| qwen3:0.6b, 2 vCPU | 5/5 ; moyenne 16,20 s (max 20,50) ; 7,05 tokens/s ; ≥ 4,73 Gio ; 0 OOM → **1 vCPU conservé**, pas de gain mesuré |
| BGE-M3 (2 essais) | dimension 1 024 ; similarité factures/factures 0,8734 contre factures/agriculture 0,4951 ; 16,05 et 16,16 s ; ≥ 4,31 Gio ; 0 OOM |
| Contrôle préalable mémoire | a bloqué un test à 4,8 Gio disponibles |
| Passerelle authentifiée (V0.1) | premier test HTTP en échec (`Connection reset by peer` au démarrage) |

Réponses de qwen3:0.6b parfois tronquées ou imprécises : 10 inférences techniques
≠ 10 validations métier. qwen3:4b, qwen3:8b présents sur le VPS : **non qualifiés**.

## Incident de coordination

Deux intervenants pilotaient le même projet Compose `dsig-ai-gateway` depuis deux
répertoires : chacun arrêtait les conteneurs de l'autre. Règle : un seul
intervenant à la fois sur le VPS, services IA arrêtés entre les campagnes.

## Reste à qualifier sur le VPS

Non-régression **fonctionnelle** des SaaS (`config/saas-endpoints.txt` absent :
seuls les conteneurs sont comparés) ; routage séquentiel qwen3 + BGE-M3 via la
passerelle ; OCR et RAG cités (profil Enterprise, non dimensionné) ; restauration
chronométrée ; charge ; candidat Enterprise.

---

# Compléments V21–V22 (2026-12-09)

| Exécution | Résultat |
|---|---|
| PR #31 `integration` | 67 passés, 0 ignoré, dont 4 V21 : documents/audit isolés par tenant via l'API, RLS seule bloquante |
| PR #31 `ci` | unitaires, contrat SDK, TypeScript bout en bout, Playwright 3/3 (13 écrans branchés) |
| PR #32 `ci` | licences npm : 0 problème (cockpit 75 paquets, SDK 23) |
| `rag-eval` 48231583485 | BGE-M3 rappel@3 0,972 / MRR@5 0,959 ; qwen3:1.7b 6/6 cité, 4/4 refus ; pic 1 831 Mio / 2 048, 0 OOM (`docs/RAG-EVAL.md`) |

| PR #34 `integration` | journal d'audit réellement alimenté (il ne l'était par aucun code) : `document.ingest`, `retention.purge`, `tenant.erase` vérifiés sur PostgreSQL réel ; 67 passés, 0 ignoré |
| PR #35 `ci` cockpit | Playwright Ultra-Lite 3/3 + **Enterprise 4/4** (PostgreSQL + Valkey réels, aucun test ignoré) |

VPS : toujours rien exécuté par cette campagne.

---

# Complément V27 — gouvernance des approbations (PR #56, 2026-12-09)

Commit final relu : `e605f95`. Commit de fusion : `2d1c4b7` (`integration/v21-v30`, 12:15:35Z).
Le développeur et le relecteur sont deux sessions distinctes.

## Relecture indépendante

Les preuves sont conservées en commentaires sur la PR.

| Étape | Commit | Verdict | Preuve |
|---|---|---|---|
| Relecture initiale | `8e7d5d3` | changements demandés. Bloquant : une annulation durable était ignorée après une perte de Valkey, et le rejeu faisait renaître l'exécution en RUNNING. | [#issuecomment-7549846122](https://github.com/skaba89/dsig-ai-gateway/pull/56#issuecomment-7549846122) |
| Réponse de l'auteur | `85aa7a8` | correctifs et tests. Un second trou a été trouvé : une annulation interrompue laissait passer une approbation. | [#issuecomment-7549953193](https://github.com/skaba89/dsig-ai-gateway/pull/56#issuecomment-7549953193) |
| Re-relecture | `85aa7a8` | point bloquant levé | [#issuecomment-7549971214](https://github.com/skaba89/dsig-ai-gateway/pull/56#issuecomment-7549971214) |
| Relecture du SHA final | `2c294f6` + `e605f95` | approuvable si la CI est entièrement verte | [#issuecomment-7550405682](https://github.com/skaba89/dsig-ai-gateway/pull/56#issuecomment-7550405682) |

Un défaut a été trouvé par la CI, pas par la relecture. Sur `2c294f6`, `lint + sast + unit` a échoué sur bandit
`B608` (requête SQL construite par f-string dans la migration 0007). Le correctif `e605f95` écrit le SQL
en littéraux, sans `nosec` et sans modifier le contrôle. Le test
`test_0007_retention_floor_literal_matches_min_days` vérifie que le plancher écrit en dur vaut `MIN_DAYS`.

## Exécutions

| Exécution | Commit | Résultat |
|---|---|---|
| 10 contrôles de la PR | `e605f95` | **10/10 verts** : lint + sast + unit, postgres-valkey, rehearsal, backup-restore, images, cockpit, SDK, ML, dépendances, compose |
| `ci` 48299737496 (après fusion) | `2d1c4b7` | unitaires **340 passés, 7 ignorés**, 13 désélectionnés (avant fusion, `c5b066a` : 309 / 6) ; ML : 0 ignoré (contrôlé par le workflow) |
| `integration` 48299736486 (après fusion) | `2d1c4b7` | **108 passés**, 0 ignoré, 69 désélectionnés (avant : 96) |
| `backup-restore` 48299736552 (après fusion) | `2d1c4b7` | vert |

- **Le 7ᵉ test ignoré en unitaire** est le module d'intégration V27. Il se saute lui-même sans
  `TEST_OWNER_DATABASE_URL`, et il est exécuté dans `integration` contre PostgreSQL et Valkey réels
  (+12 tests).
- **Couverture réelle :**
  - annulation durable qui survit à une perte de Valkey ;
  - `TRUNCATE` du journal d'audit refusé, même pour le propriétaire ;
  - isolation par tenant ;
  - séparation des responsabilités.
- **Non couvert :**
  - aucune exécution sur le VPS ;
  - moteur non exposé par l'API (voir `docs/WORKFLOWS.md`) ;
  - l'évaluation documentaire (`doc-eval`, OCR) n'a pas été relancée sur `2d1c4b7`, car le workflow
    ne se déclenche que si certains chemins changent. Dernier run vert : `c5b066a`, juste avant la fusion.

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
