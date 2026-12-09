# Campagne Enterprise V21–V30 : baseline, coordination, propriété des fichiers

Date : 2026-12-09. Branche d'intégration : `integration/v21-v30`.

## Baseline qualifiée

| Référence | Commit | Preuve |
|---|---|---|
| Baseline déclarée par le brief | `b8dee3c` (#29, 59/100) | CI verte |
| **Baseline réelle de cette campagne** | `79093c3` (`integration/v11-v20`, #37) | CI `ci`, `integration`, `backup-restore`, `rag-eval` vertes ; 63/100 |
| `main` | `3c4cd97` (#30 fusionnée : V11–V20 + API d'administration + licences npm) | 12 commits de retard sur `integration/v11-v20` |

Ajouts entre `b8dee3c` et `79093c3` : API d'administration en lecture et cockpit
complet (#31), licences npm (#32), évaluation RAG mesurée (#33), journal d'audit
réellement alimenté + migration 0005 (#34), e2e cockpit Enterprise (#35),
qualification réelle VPS par la session OVH (#36), maturité (#37).

**Numérotation.** Ces ajouts avaient été désignés « V21/V22 » avant ce brief. Ils
font désormais partie de la **baseline** ; les numéros V21–V30 désignent les lots
A–J de cette campagne.

## Sessions en cours : ne pas interférer

| Session | Périmètre | Fichiers qui lui appartiennent (non modifiés ici) |
|---|---|---|
| Audit de l'ancien prototype | rapport de transfert (PR #39, brouillon) | `docs/TRANSFERT-V20.md`, `tests/unit/test_v01_compat.py` |
| Qualification opérationnelle V20 (VPS) | E01–E15 (PR #38) ; Q01–Q08 | `docs/OVH-E01-E15.md`, `docs/qualification/**`, `scripts/qualification/**`, `tests/qualification/**`, section §A de `docs/QUALIFICATION.md` |

Cette campagne **n'exécute rien sur le VPS**. Les lots produisent du code, des tests
CI et des procédures ; les mesures OVH restent aux sessions OVH.

## Propriété des fichiers par lot

Fichiers structurants partagés : `app/gateway/main.py`, `contracts/__init__.py`,
`docs/openapi.json`, `sdk/*/types*`, `docs/MATURITY.md`. Un seul lot les modifie à la
fois : un lot qui ajoute une route ne touche `main.py` que pour une ligne
`include_router` ; OpenAPI et les types SDK sont **régénérés**, jamais édités à la main.

| Lot | Chantier | Fichiers propres |
|---|---|---|
| A V21 | qualification opérationnelle (consolidation) | `docs/OPERATIONS-EVIDENCE.md`, `tests/contract/**` |
| B V22 | resource intelligence | `app/gateway/resources/**`, `tests/unit/test_resources*.py` |
| C V23 | intelligence documentaire | `app/gateway/documents/**` (hors `isolate.py`), migration dédiée |
| D V24 | RAG Enterprise | `app/gateway/rag/**`, `app/gateway/routers/rag.py`, migration dédiée, `tests/rag_eval/**` |
| E V25 | Guinea Tender IA | `sdk/python/dsig_gateway/integrations/guinea_tender*.py`, `domain/tender/**` |
| F V26 | Kora Finance | `sdk/python/dsig_gateway/integrations/kora*.py`, `domain/finance/**` |
| G V27 | workflows | `app/gateway/workflows/**` |
| H V28 | SDK et connecteurs | `sdk/**` (hors types générés), `integrations/catalog.json` |
| I V29 | cockpit | `cockpit/**` |
| J V30 | résilience, release | `scripts/1*.sh`, `scripts/4*.sh`, `.github/workflows/release.yml`, `backup-restore.yml` |

Ordre des migrations : une seule tête Alembic (`tests/unit/test_migrations_chain.py`).
Chaque lot qui en crée une la chaîne sur la tête du moment, au moment de la fusion.

## État fonctionnel initial (avant les lots)

| Lot | Existant réutilisé | Manquant |
|---|---|---|
| B | registre des modèles, disjoncteurs, routage par mémoire de l'hôte, limiteur à une inférence, quotas Valkey, cache signé par tenant | registre des capacités matérielles (cgroup), admission par priorité d'application, abstraction multi-nœuds |
| C | PDF, DOCX, XLSX, images ; OCR Tesseract ; extraction isolée ; validation (taille, type, bombes) | antivirus, tableaux structurés, champs, classification, versionnement, validation humaine |
| D | pgvector, BGE-M3 mesuré, citations, isolation RLS, refus sans source, prompt anti-injection | recherche hybride, suppression effective par API, contrôle des réponses non fondées, réindexation |
| E/F | adaptateurs V16 (drapeaux désactivés, mode dégradé), ML (prévision, anomalies) | extraction déterministe (DAO, factures), matrice de conformité, doublons, suggestions d'écritures |
| G | file de travaux (priorités, idempotence, retries, DLQ) | moteur de workflows, approbations |
| I | 13 écrans sur sources réelles | alertes, versions, nœuds |
| J | sauvegarde age, restauration isolée, SBOM, signature cosign, porte de release | stockage distant réel, tests de charge isolés |
