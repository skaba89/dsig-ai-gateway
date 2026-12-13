# Matrice de propriété des fichiers et organisation des lots

Un fichier structurant n'a qu'un propriétaire à la fois. Un lot qui doit
toucher un fichier dont il n'est pas propriétaire ouvre une PR séparée sur la
fondation, fusionnée avant lui.

## Branches

```
main  ← protégée : fusion uniquement par décision DSIG
 └─ integration/v03-v10   ← branche d'intégration contrôlée (CI verte obligatoire)
      ├─ feature/v03-persistence
      ├─ feature/v04-queue-cache
      ├─ feature/v05-document-ocr
      ├─ feature/v06-rag              (dépend de V03 : pgvector)
      ├─ feature/v07-v10-machine-learning
      ├─ feature/v08-v09-multimodal
      └─ feature/security-quality-gates
```

## Propriété

| Chemin | Propriétaire | Remarque |
|---|---|---|
| `app/gateway/contracts/**` | fondation | figé ; modification = PR dédiée |
| `app/gateway/main.py`, `deps.py`, `auth.py`, `config.py`, `limiter.py`, `llm.py` | fondation | les lots ajoutent des routeurs, pas de middleware |
| `app/gateway/db/**`, `app/migrations/**`, `app/alembic.ini` | V03 | seul lot à créer des migrations ; les autres demandent une migration à V03 |
| `app/gateway/queue/**` | V04 | |
| `app/gateway/documents/**`, `app/gateway/routers/documents.py` | V05 | |
| `app/gateway/rag/**`, `app/gateway/routers/rag.py` | V06 | |
| `ml/**` (image séparée) | V07/V10 | dépendances lourdes hors image Ultra-Lite |
| `docs/MULTIMODAL.md`, `app/gateway/contracts/multimodal.py` | V08/V09 | contrats seulement |
| `.github/workflows/**`, `tests/security/**` | sécurité | |
| `compose.yaml` | fondation | Ultra-Lite |
| `compose.enterprise.yaml` | fondation, sections ajoutées par V03/V04 | une section de service par lot |
| `scripts/0*.sh`, `scripts/1*.sh`, `scripts/lib.sh` | fondation | |
| `app/requirements*.txt` | fondation | un lot ajoute ses lignes dans sa PR, conflits résolus à l'intégration |

## Ordre de fusion

1. fondation (contrats, scripts, CI)
2. V03 et V04 en parallèle
3. sécurité (s'appuie sur V03 pour les tests RLS)
4. V05 puis V06
5. V07/V10, puis V08/V09 (désactivés)

## Campagne V11–V20

```
main
 └─ integration/v11-v20          ← CI verte obligatoire avant toute fusion
      ├─ feature/v11-v20-foundation   (contrats admin, quotas, métriques, corrélation) — fusionnée en premier
      ├─ feature/v11-ovh-qualification
      ├─ feature/v11-model-router
      ├─ feature/v12-quotas-billing
      ├─ feature/v13-enterprise-security
      ├─ feature/v14-admin-cockpit
      ├─ feature/v15-sdk
      ├─ feature/v16-saas-integrations
      ├─ feature/v17-observability
      ├─ feature/v18-backup-recovery
      ├─ feature/v19-delivery
      └─ feature/v20-qualification
```

| Chemin | Propriétaire | Remarque |
|---|---|---|
| `app/gateway/contracts/admin.py`, `quota.py`, `metrics.py`, `routers/metrics.py` | fondation V11-V20 | interfaces stables ; un lot ajoute un champ optionnel par PR dédiée |
| `scripts/2*.sh`, `docs/DEPLOY-OVH.md` | V11-A qualification OVH | lecture seule par défaut sur le VPS |
| `app/gateway/router/**`, `app/gateway/llm.py`, `app/gateway/routers/chat.py`, `routers/models.py`, `app/gateway/router/models.json` | V11 routeur | |
| `app/gateway/quotas/**`, `routers/usage.py`, `app/gateway/quotas/plans.json`, migration `0003_*` | V12 quotas | seule exception à la règle « migrations = V03 », déclarée ici |
| `app/gateway/auth.py`, `scripts/keys.py`, `docs/RGPD*.md`, `docs/DPIA*.md`, `docs/RETENTION.md`, migration `0004_*` | V13 sécurité | |
| `cockpit/**` | V14 cockpit | la clé d'administration reste côté serveur (BFF) |
| `sdk/**` | V15 SDK | |
| `sdk/python/dsig_gateway/integrations/**`, `docs/INTEGRATIONS.md` | V16 intégrations | feature flags désactivés par défaut |
| `deploy/observability/**`, `scripts/3*.sh` | V17 observabilité | |
| `scripts/10-backup.sh`, `scripts/18-*.sh`, `docs/PRA.md` | V18 sauvegarde | |
| `.github/workflows/release.yml`, `deploy/caddy/**` | V19 livraison | aucun déploiement sans autorisation |
| `tests/rag_eval/**`, `docs/QUALIFICATION*.md`, `docs/MATURITY.md`, `docs/GO-NO-GO.md` | V20 qualification | |

## Campagne G01–G30

Une branche `campagne-g/<lot>` et un worktree par lot, tous depuis `main`. Fichiers par lot et dépendances :
[rapport de campagne](CAMPAIGN-G01-G30.md).

| Chemin | Propriétaire | Remarque |
|---|---|---|
| `dev-accelerator/**` | Dev Accelerator | partage interne dans `dev-accelerator/owners.json` |
| `scripts/qualification/**`, `.github/workflows/model-bench.yml` | G04, G21, G23 | bancs sur runner, jamais sur le VPS |
| `cursor-industrialisation/**` | Cursor | exclusif |
| `docs/CAMPAIGN-G01-G30.md` | G30 | |
