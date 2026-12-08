# Quotas et abonnements (V12)

Activation : `QUOTAS_ENABLED=true` + `REDIS_URL` (Valkey) ; plans dans
`PLANS_FILE` (défaut : `app/gateway/quotas/plans.json`). Désactivé, la passerelle
se comporte comme avant V12 (aucune limite de plan).

## Plans proposés (à valider par DSIG : montants et tarifs)

| Compteur | Période | Starter | Business | Enterprise |
|---|---|---|---|---|
| `requests_per_day` (chat) | jour UTC | 300 | 2 000 | 10 000 |
| `rag_queries_per_day` | jour UTC | 200 | 1 000 | 5 000 |
| `jobs_per_day` | jour UTC | 50 | 500 | 3 000 |
| `documents_per_month` (extraction + ingestion RAG) | mois UTC | 100 | 1 000 | 10 000 |
| `tokens_per_month` (tokens locaux, entrée + sortie) | mois UTC | 200 000 | 2 000 000 | 20 000 000 |
| concurrence (appels simultanés du tenant) | instant | 1 | 2 | 4 |
| taille max. d'un document | — | 5 Mio | 10 Mio | 10 Mio |
| priorité de travail la plus urgente | — | 6 | 3 | 0 |

Ces volumes sont des plafonds contractuels ; la capacité réelle du VPS (une
inférence à la fois) reste le facteur limitant et n'a pas encore été mesurée sur OVH.

## Affectations

```json
{"assignments": {"kora-finance": {"plan": "business",
   "apps": {"kora-web-backend": {"requests_per_day": 500}}}}}
```

Un plafond d'application s'ajoute à celui du tenant (les deux doivent être respectés).
Sans affectation et sans `default_plan`, l'appel est refusé (`no_plan`).

## Garanties (testées)

| Garantie | Preuve |
|---|---|
| Réservation atomique (Lua) de toutes les limites, ou d'aucune | `tests/integration/test_v12_quotas.py` : 40 appels simultanés, limite 7 → exactement 7 acceptés (Valkey réel) |
| Refus **avant** l'inférence (429 `quota_exceeded`, `Retry-After` = fin de période) | `tests/unit/test_quotas.py` |
| Un appel en erreur ne consomme rien | idem, + 20 échecs concurrents sur Valkey réel |
| Tokens réservés par estimation prudente puis corrigés aux tokens réels | idem |
| Rejeu idempotent d'un travail compté une seule fois | idem |
| Valkey indisponible → 503 `quota_unavailable` (jamais d'accès gratuit) | idem |
| Historique : flux `usage:events` (sans contenu) → table `usage_events` (RLS), copie idempotente | test d'intégration PostgreSQL |

Copie de l'historique : `python -m gateway.quotas.flush` (timer toutes les minutes).
Consultation par l'appelant : `GET /v1/usage` (scope `usage:read`), limitée à son tenant.

## Non fait (V15/V20)

Facturation (prix, factures), rapprochement comptable, tableau de bord des
abonnements (V14), alertes de seuil (V17).
