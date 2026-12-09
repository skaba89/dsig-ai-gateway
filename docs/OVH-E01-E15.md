# Campagne de qualification réelle OVH E01–E15 (V20)

Version qualifiée sur le VPS : `b8dee3c` (`integration/v11-v20`), répertoire
`/home/ubuntu/dsig-ai-gateway-v20`. Une seule session pilote le projet Compose
`dsig-ai-gateway` sur le VPS. Ce document consigne l'audit initial (2026-12-09)
et l'état de chaque chantier ; les mesures sont dans `docs/QUALIFICATION.md`.

## 1. Audit des scripts (lus avant toute exécution)

| Script | Présent `b8dee3c` | Rôle | Constat |
|---|---|---|---|
| `00-audit-vps.sh` | oui | inventaire lecture seule | exécuté (étape 1) |
| `14-qualification.sh` | oui | sécurité + inférence locales | recoupé par `24` (qui appelle `22` et `05`) |
| `18-restore-test.sh` | oui | restauration isolée PostgreSQL/Valkey (`--network none`, tmpfs) | **profil Enterprise** : en Ultra-Lite il n'y a ni base ni Valkey ; restauration des fichiers à qualifier à part (E13) |
| `20-memory-budget.sh` | oui | budget calculé (`membudget.py`) | voir §3 |
| `21-ai-watchdog.sh` | oui | garde-fou : arrête Ollama seul, passerelle maintenue (`/readyz` 503) | commentaire d'en-tête obsolète (« max(1 Gio, 10 %) ») : le code applique 3 072 Mio (`ovh-lib.sh`) |
| `22-inference-measure.sh` | oui | inférence via la passerelle + pic mémoire + OOM | exécuté : 21/24 qwen3:1.7b |
| `23-saas-regression.sh` | oui | instantané avant/après (conteneurs + URL de santé) | `config/saas-endpoints.txt` créé le 2026-12-09 (9 URL) |
| `24-ovh-qualification.sh` | oui | orchestration étapes 1 et 2 | exécuté ; **E01** : `state/images.lock` est relevé avant la construction de la passerelle et capture l'image de l'ancienne installation |

## 2. Contrat API V20

`create_app()` à `b8dee3c` produit **exactement** `docs/openapi.json`
(12 opérations) :

| Opération | Scope | Disponibilité en Ultra-Lite (Ollama + passerelle) |
|---|---|---|
| `GET /healthz`, `GET /readyz` | — | oui |
| `GET /metrics` | `metrics:read` | oui |
| `GET /v1/models` | `models:read` | oui |
| `POST /v1/chat` | `chat` | oui |
| `GET /v1/usage` | `usage:read` | non : quotas désactivés sans Valkey (404 `quotas_disabled`) |
| `POST /v1/jobs`, `GET/DELETE /v1/jobs/{id}` | `jobs:write` / `jobs:read` | non : 503 `queue_unavailable` sans Valkey |
| `POST /v1/documents/extract` | `documents:write` | OCR en processus isolé, sans base : à qualifier (E08) |
| `POST /v1/rag/documents`, `POST /v1/rag/query` | `rag:write` / `rag:read` | non : 503 `rag_unavailable` sans PostgreSQL ni embeddings |

Les API d'administration V21 (`/v1/admin/*`) ne sont pas dans `b8dee3c`.

## 3. E03 — budget mémoire et profil Lite

Formule (`membudget.py`) : Σ limites IA + 64 Mio par conteneur + réserve
max(3 072 Mio, 10 % RAM). Ultra-Lite avec `OLLAMA_MEM_LIMIT=2g` :
2 048 + 512 + 128 + 3 072 = **5 760 Mio requis**.

| Poste | Budget | Mesuré sur le VPS (2026-12-09) |
|---|---|---|
| Ollama (qwen3:1.7b) | 2 048 | pic 1 879–1 912 Mio |
| Passerelle | 512 | pic 73–91 Mio |
| Disponible minimum pendant l'inférence | ≥ 3 072 (réserve) | 3 996–4 003 Mio |

La réserve de 3 Gio n'est pas abaissée. Deux seuils coexistent :
le budget calculé (5 760 Mio) et un contrôle conservateur de l'audit
indépendant (6 Gio = 6 144 Mio). Au repos, le VPS offre 5 900–6 180 Mio :
sous le seuil de 6 Gio. **Décision DSIG (2026-12-09) : le budget calculé de
5 760 Mio fait foi** pour les fenêtres de mesure ; la réserve de 3 Gio reste
protégée par le superviseur en place. Pistes sans toucher à la réserve, chacune soumise à validation :
limite passerelle 512 → 256 Mio (pic mesuré 91 Mio), Valkey 128 Mio pour E10/E11.

## 4. Garde-fous en place sur le VPS (E14)

| Garde-fou | Source | Comportement |
|---|---|---|
| `dsig-ai-supervisor.service` (actif) | `~/dsig-ai-gateway/scripts/operations/supervisor-ai.sh` (**ancien répertoire**) | toutes les 5 s ; si MemAvailable < 3 Gio ou disque < 10 Gio : `docker compose stop gateway ollama`, reprise manuelle |
| `21-ai-watchdog.sh` (dépôt) | non installé en timer | arrête Ollama seul, passerelle maintenue en mode dégradé |

Le superviseur agit sur le projet Compose `dsig-ai-gateway`, donc aussi sur les
conteneurs V20. Règle du dépôt : **un seul garde-fou permanent**. Réconcilier
(E02/E14) demande une validation DSIG : soit repointer le superviseur sur
`~/dsig-ai-gateway-v20`, soit le remplacer par le timer `21-ai-watchdog`.

## 5. État des chantiers

| Chantier | État | Dépend de |
|---|---|---|
| E01 provenance de l'image | image `dsig-ai-gateway:local` `sha256:a277011c…` construite sur le VPS le 2026-12-09 05:00 depuis `b8dee3c` ; pas de label de révision ; `images.lock` faux (§1) | correctif de script |
| E02 réconciliation répertoire | constat fait (§4) | validation DSIG |
| E03 profil Lite | analyse faite (§3) | validation DSIG du seuil |
| E04 healthz/readyz | **PASS** (§6) | — |
| E05 authentification | **PASS** 10/10 (§6) | — |
| E06 /v1/chat | qwen3:1.7b **PASS** (§6) et 21/24 fonctionnel ; qwen3:0.6b : présent dans le volume (`installed: true`) mais désactivé au registre | décision : activer 0.6b pour E06 |
| E07 /v1/models | **PASS** (§6) | — |
| E08 OCR synthétique | à préparer | — |
| E09 RAG cité et isolé | indisponible en Ultra-Lite ; prouvé en CI (`rag-eval`) | profil dimensionné |
| E10 quotas et concurrence | indisponible sans Valkey ; prouvé en CI | validation Valkey |
| E11 travaux asynchrones | indisponible sans Valkey ; prouvé en CI | validation Valkey |
| E12 métriques et usages | `/metrics` **PASS** ; `/v1/usage` 404 `quotas_disabled` comme attendu sans Valkey | validation Valkey |
| E13 sauvegarde et restauration V20 | sauvegarde PASS (non chiffrée) ; restauration à faire | clé publique age |
| E14 garde-fou et reprise | mode dégradé et reprise **PASS** (§6) ; superviseur conservé tel quel (décision DSIG) | — |

## 6. Fenêtre de mesure E (2026-12-09 05:36–05:37 UTC)

Seuil mémoire retenu par DSIG : budget calculé 5 760 Mio (6 021 disponibles au
départ). Clés de qualification : `chat` seul, et lecture seule
(`models:read`, `metrics:read`, `usage:read`), fichiers 0600, jamais affichées.
Services IA arrêtés en fin de fenêtre. Résultats : `state/e-window-20261209T053652Z.json`.

| Contrôle | Résultat |
|---|---|
| E04 `/healthz` 200 ; `/readyz` 200, contrôles ollama/modèle/clés ok | PASS |
| E05 sans clé : 401 + `www-authenticate: Bearer` + `request_id` | PASS* |
| E05 clé invalide 401 ; clé `chat` sur `/v1/models` et `/metrics` : 403 ; clé lecture sur `/v1/chat` : 403 | PASS (4) |
| E05 corps 64 Kio > 32 Kio : 413 ; validation 422 sans écho de l'entrée | PASS (2) |
| E05 `x-request-id` de corrélation repris ; `nosniff` + `no-store` | PASS* (2) |
| E07 `/v1/models` : moteur up, défaut qwen3:1.7b installé et activé ; qwen3:0.6b installé, désactivé | PASS |
| E06 `/v1/chat` qwen3:1.7b : « 17 + 25 = 42 », 14,6 s (35 → 19 tokens, modèle froid) | PASS |
| E06 qwen3:8b demandé : 400 `model_not_allowed`, aucun chargement | PASS |
| E12 `/metrics` (157 lignes, `dsig_http_requests_total`, `dsig_http_request_seconds`) | PASS |
| E12 `/v1/usage` : 404 `quotas_disabled` (Ultra-Lite sans Valkey) | PASS (attendu) |
| E14 Ollama arrêté : `/readyz` 503 `ollama: unreachable` ; `/v1/chat` 503 `model_unavailable`, aucune 500 | PASS (2) |
| E14 reprise : `/readyz` 200 en **2,0 s** après redémarrage d'Ollama | PASS |
| Non-régression SaaS (9 URL + conteneurs) avant/après | PASS, aucun écart |

**19/19.** \* Trois contrôles d'en-têtes ont d'abord échoué par un défaut **du script
de test** (noms d'en-têtes recherchés avec casse, alors qu'uvicorn les émet en
minuscules) ; vérifiés ensuite par `curl -si` brut sur la passerelle seule :
`www-authenticate: Bearer`, `x-request-id: qualif-e05-correl-01`,
`x-content-type-options: nosniff`, `cache-control: no-store`.
| E15 intégrations | adaptateurs V16 drapeaux désactivés (CI) | choix du pilote |
