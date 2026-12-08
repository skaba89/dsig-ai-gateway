# Contrats API et données v1

Source de vérité : `app/gateway/contracts/` (Pydantic) et `docs/openapi.json`
(régénéré par `scripts/export_openapi.py`, vérifié en CI).

## Règles d'évolution

- Ajout d'un champ **optionnel** : autorisé.
- Renommage, suppression, changement de type : nouvelle version (`/v2`), période de dépréciation.
- Un lot n'a pas le droit de redéfinir un modèle du dossier `contracts/` ; il l'importe.
- Toute modification de `contracts/` passe par une PR dédiée, revue avant les lots.

## Conventions transverses

| Sujet | Règle |
|---|---|
| Authentification | `Authorization: Bearer <clé>` ; la clé est résolue en `Principal{tenant, app, scopes}` côté serveur. **Le tenant n'est jamais lu dans le corps de requête.** |
| Scopes | `chat`, `jobs:write`, `jobs:read`, `documents:write`, `documents:read`, `rag:read`, `rag:write`, `metrics:read`, `models:read`, `usage:read`, `admin:read`, `admin:write`, `*` (admin) |
| Erreurs | `{"error": {"code", "message", "request_id"}}` ; les données soumises ne sont jamais renvoyées |
| Traçabilité | en-tête `X-Request-ID` sur toutes les réponses ; un `X-Request-ID` entrant conforme à `^[A-Za-z0-9][A-Za-z0-9_-]{7,63}$` est repris (corrélation SaaS → Gateway), sinon remplacé |
| Limitation | 429 + `Retry-After` ; codes `rate_limited` (par clé), `busy` (file d'inférence pleine), `quota_exceeded` (plan V12) |
| Quotas | toute route consommatrice passe par `app.state.quotas.guard(principal, kind)` : réservation avant, confirmation avec les tokens réels après succès, remboursement en cas d'échec. `kind` ∈ `chat`, `document`, `rag_ingest`, `rag_query`, `job:<type>` |
| Taille | `Content-Length` obligatoire ; 32 Kio par défaut, surcharges par préfixe (uploads V05) |
| Champs inconnus | refusés (`extra=forbid`) |

## Endpoints

| Méthode | Chemin | Scope | Lot | État |
|---|---|---|---|---|
| GET | `/healthz` | public | fondation | livré |
| GET | `/readyz` | public | fondation | livré (Ollama + modèle + clés) |
| POST | `/v1/chat` | `chat` | fondation | livré |
| POST | `/v1/jobs` | `jobs:write` | V04 | livré |
| GET | `/v1/jobs/{id}` | `jobs:read` | V04 | livré |
| DELETE | `/v1/jobs/{id}` | `jobs:write` | V04 | livré (annulation) |
| POST | `/v1/documents/extract` | `documents:write` | V05 | livré (synchrone, ≤ 10 Mio) |
| POST | `/v1/rag/documents` | `rag:write` | V06 | livré |
| POST | `/v1/rag/query` | `rag:read` | V06 | livré |
| GET | `/metrics` | `metrics:read` | V17 (fondation) | livré (Prometheus, étiquettes sans donnée client) |
| — | ML : jobs `ml_forecast`, `ml_classify`, `ml_anomaly`, `ml_optimize` via `/v1/jobs` | `jobs:write` | V07/V10 | worker ML désactivé par défaut |
| — | STT/TTS/vision : jobs `stt`, `tts`, `vision` | — | V08/V09 | refusés (400) |

Il n'existe pas de joker partiel : `jobs:read` et `jobs:write` sont distincts ; seul `*` donne tous les droits.

## Contrat de données (V03)

Toutes les tables métier portent `tenant_id` (FK `tenants`) et sont soumises à
une politique RLS `tenant_id = current_setting('app.tenant_id')`. Le rôle
applicatif n'est pas propriétaire des tables et n'a pas `BYPASSRLS`.

| Table | Rôle | Clés / contraintes principales |
|---|---|---|
| `tenants` | client DSIG | `slug` unique, statut `active/suspended` |
| `applications` | application d'un tenant | unique `(tenant_id, slug)` |
| `credentials` | clés (hachées SHA-256) | `key_sha256` unique, `scopes text[]`, `disabled_at` |
| `models` | modèles autorisés et licences | `name` unique, `licence`, `qualified_at` |
| `jobs` | travaux asynchrones | unique `(tenant_id, idempotency_key)`, statut contrôlé par CHECK |
| `documents` | fichiers reçus | unique `(tenant_id, sha256)`, taille bornée |
| `document_chunks` | morceaux + `embedding vector` | index HNSW cosinus, FK document `ON DELETE CASCADE` |
| `quotas` | limites par tenant | période, plafond requêtes/tokens/octets |
| `usage_events` | consommation | append-only |
| `audit_log` | journal d'audit | append-only (UPDATE/DELETE révoqués) |
