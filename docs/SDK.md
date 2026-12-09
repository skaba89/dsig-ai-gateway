# SDK (V15) — Python et TypeScript

Deux clients **côté serveur uniquement**. La clé d'accès est lue dans l'environnement du backend
(`DSIG_GATEWAY_URL`, `DSIG_GATEWAY_KEY`) ; le client TypeScript refuse de s'instancier dans un navigateur.
Un frontend appelle son propre backend, jamais la passerelle.

| | Python (`sdk/python`, `dsig-gateway`) | TypeScript (`sdk/typescript`, `@dsig/ai-gateway`) |
|---|---|---|
| Dépendances | httpx | aucune (fetch natif, Node ≥ 20) |
| Types | `dsig_gateway.types` (TypedDict) | `src/types.ts` |
| Exemple | `sdk/python/examples/basic.py` | `sdk/typescript/examples/basic.ts` |

Version 0.5.0 = version de l'API de la passerelle (`info.version` de l'OpenAPI, sans le suffixe `-dev`).

## Contrat

- Les types des deux SDK sont **générés** depuis `docs/openapi.json` (`python scripts/gen_sdk_types.py`) ;
  la CI régénère et échoue sur toute différence.
- Chaque opération `/v1` de l'OpenAPI doit être couverte par une méthode (test dans chaque SDK).
- Python : tests de contrat contre l'**application réelle** (authentification, validation, quotas Valkey via
  fakeredis, files) ; seul Ollama est simulé.
- TypeScript : test bout en bout contre la passerelle réelle lancée par `tests/sdk/serve_fake.py` (même principe).
- Ce que ces tests ne prouvent pas : la qualité des réponses du modèle, le comportement sur le VPS.

### Administration en lecture (V21, scope `admin:read`)

`admin_organization()`, `admin_security()`, `admin_config()`, `admin_jobs()`,
`admin_documents(limit)`, `admin_audit(limit)` (TypeScript : `adminOrganization()`…).
Toujours le tenant de la clé ; jamais d'empreinte de clé, d'URL ni de contenu de
document. Documents et audit : `UnavailableError` (503) sans PostgreSQL.

## Erreurs

`GatewayError` (status, code, message, request_id, retry_after) et ses sous-classes :
`AuthenticationError` (401), `PermissionDeniedError` (403), `QuotaExceededError` (429 `quota_exceeded`),
`RateLimitedError` (429 de débit), `UnavailableError` (503), `InvalidRequestError` (autres 4xx).
TypeScript ajoute `TransportError` (pas de réponse HTTP).
`DeadlineExceededError` signale l’épuisement du délai global. En Python, cette
erreur hérite de `TimeoutError`. En TypeScript, elle hérite de `TransportError`.
Elle n’est levée que si **aucune réponse** n’a été reçue à temps : une réponse reçue
(succès ou erreur HTTP) est toujours rendue telle quelle, même si l’échéance tombe
pendant son traitement, car la passerelle a déjà exécuté et facturé la requête.

## Nouvelles tentatives (bornées : `max_retries`, `max_retry_wait_s`)

| Situation | Réessayé ? |
|---|---|
| 429 de débit, 503 | oui, après `Retry-After` (secondes ou date HTTP) |
| 429 `quota_exceeded`, 4xx | jamais |
| Erreur de connexion (Python : requête non partie) | oui |
| Délai de lecture dépassé / erreur réseau sans réponse | seulement GET, DELETE, travaux (clé d'idempotence), ingestion RAG |

Un `chat` ou une requête RAG sans réponse n'est pas réessayé : la passerelle a pu le traiter et le décompter.
Les travaux reçoivent toujours une clé d'idempotence (aléatoire si non fournie) ; `request_id`
(`X-Request-ID`) permet de corréler un appel avec les journaux de la passerelle.

## Délais et attente des travaux

- `timeout_s` (Python) et `timeoutMs` (TypeScript) fixent le budget d’une
  opération SDK, y compris les nouvelles tentatives et leurs pauses. Le SDK
  utilise une horloge monotone. Le plafond de connexion Python
  `connect_timeout_s` et les délais du client HTTP fourni s’appliquent dans
  la limite du budget restant au début d’une tentative.
- Le client TypeScript annule la lecture réseau et du corps à l’expiration.
  HTTPX synchrone applique ses délais par phase ou période d’inactivité. Un
  transport Python qui ignore ces limites, ou une réponse qui arrive en plusieurs
  fragments, peut rendre la main après le délai global. Le SDK rejette alors
  la réponse tardive et ne lance aucune nouvelle tentative.
- `wait_job(id, timeout_s, poll_s)` et `waitJob(id, timeoutMs, pollMs)` utilisent
  le même délai global pour tous les GET successifs et leurs pauses. Une
  réponse `failed` indique une erreur transitoire et la lecture continue
  jusqu’à `succeeded`, `cancelled` ou `dead_lettered`, ou jusqu’à expiration.
