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
| POST | `/v1/structured` | `structured` | A01 (FINAL99 Kora) | proposé : fermé par défaut (registre opérateur vide, tâche `structured` absente du registre des modèles) ; voir `docs/STRUCTURED-V1.md` |
| POST | `/v1/jobs` | `jobs:write` | V04 | livré |
| GET | `/v1/jobs/{id}` | `jobs:read` | V04 | livré |
| DELETE | `/v1/jobs/{id}` | `jobs:write` | V04 | livré (annulation) |
| POST | `/v1/documents/extract` | `documents:write` | V05 | livré (synchrone, ≤ 10 Mio) |
| POST | `/v1/rag/documents` | `rag:write` | V06 | livré |
| POST | `/v1/rag/query` | `rag:read` | V06 | livré |
| GET | `/metrics` | `metrics:read` | V17 (fondation) | livré (Prometheus, étiquettes sans donnée client) |
| GET | `/v1/models` | `models:read` | V11 | livré (registre, santé moteur, disjoncteurs) |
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

## Routeur de modèles (V11)

- Registre : `app/gateway/router/models.json` (ou `MODELS_FILE`). Un modèle n'est utilisable que s'il
  est `enabled` **et** listé dans `AI_ALLOWED_MODELS`. Seul le moteur local `ollama` est accepté :
  un autre moteur fait échouer le démarrage.
- Choix : modèle par défaut de la tâche (`default_for`), puis sa chaîne `fallback` (locale). Un modèle
  est écarté s'il est désactivé, disjoncté, non installé ou si `memory_mib` dépasse
  `MemAvailable − HOST_RESERVE_MIB` (sauf s'il est déjà chargé).
- Au plus 2 tentatives, jamais deux fois le même modèle. Un modèle **explicitement demandé** n'est
  jamais remplacé : en cas d'échec, 503 `model_unavailable`.
- La réponse (`ChatResponse.model`, `RagAnswer.model`) indique le modèle **réellement** utilisé.
- Aucun modèle utilisable : 503 `no_model_available` + `Retry-After`, raisons par modèle, sans inférence.
- Disjoncteur : 3 échecs consécutifs → ouvert 30 s → demi-ouvert (un essai) ; métrique `dsig_model_breaker_open`.
- Prompts versionnés : `RagAnswer.prompt_version` (ex. `rag_answer@1`) ; l'empreinte du texte est épinglée par un test.

## Performance Engine V1 — flux SSE (candidat)

`POST /v1/chat/stream` accepte exactement `ChatRequest` et le scope `chat`.
La route JSON `/v1/chat` ne change pas. La réponse `text/event-stream` transporte :

- `event: delta` : `data: {"text":"fragment"}` (contenu Ollama réel ; pas de thinking).
- `event: done` : `data: {"model":"…","request_id":"…","usage":{"prompt_tokens":12,"completion_tokens":4,"duration_ms":1000},"finish_reason":"stop"}`.
  `finish_reason` peut être `length` (afficher une réponse incomplète) ou `null`.
- `event: error` : `data: {"code":"busy","retry_after":2}`. Terminal, sans `done`.

Authentification, validation du corps et modèle non autorisé sont des erreurs HTTP avant
le flux. Quotas, admission, délai et indisponibilité après ouverture ont un événement
`error` terminal, même si HTTP vaut 200. Un EOF sans terminal est un échec. Aucun rejeu
automatique d'un stream, aucun repli après début du flux. Fermer la requête annule la lecture
Ollama et libère l'admission. Après un premier delta, un abandon conserve le décompte de
réservation (ou le coût réel si connu), afin d'éviter le contournement de quota. Avant tout
contenu, remboursement normal. La réponse porte `Cache-Control: no-store` et `X-Accel-Buffering: no`.

Le modèle demeure celui autorisé par le registre et la liste blanche opérateur. Les SDK
serveur Python (`chat_stream`) et TypeScript (`chatStream`) exposent les événements
jusqu'au terminal ; le consommateur doit traiter `error` et `length` explicitement.

## Ruptures de compatibilité

Chaque PR compare `docs/openapi.json` à sa base. Une rupture (champ retiré, devenu obligatoire, type changé…) s'affiche
en avertissement sur la PR et dans le résumé de l'exécution. **Elle ne bloque pas la fusion** : prévenir d'abord les
applications clientes. Pour contrôler avant d'ouvrir une PR :

```sh
python3 -B dev-accelerator/dsig.py api breaking --base origin/main
```
