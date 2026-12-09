# Cockpit d'administration (V14)

SPA React + TypeScript servie par un **BFF Node** (`cockpit/server/bff.ts`, aucune
dépendance d'exécution). Le navigateur ne voit **jamais** la clé de la passerelle.

| Sécurité | Mise en œuvre |
|---|---|
| Clé de la passerelle | lue par le BFF dans `GATEWAY_KEY_FILE` ; jamais renvoyée (vérifié par Playwright sur toutes les réponses et le stockage du navigateur) |
| Accès opérateur | jeton (`COCKPIT_TOKEN_FILE`, ≥ 24 caractères) échangé contre un cookie de session `HttpOnly; SameSite=Strict` (8 h, en mémoire) |
| Exposition | BFF lié à `127.0.0.1` ; accès par tunnel SSH (`ssh -L 18090:127.0.0.1:18090 <vps>`) |
| En-têtes | CSP stricte (`script-src 'self'`), `nosniff`, `no-referrer`, `no-store` ; pas de CORS |

Clé recommandée pour le BFF : rôle `operator` + `chat` pour le playground
(`scripts/keys.py add dsig-ops cockpit --role operator`, puis scope `chat` si le
playground est voulu).

## Écrans et sources de données

| Écran | Source réelle | État si absente |
|---|---|---|
| Cockpit | `/readyz`, `/metrics` (requêtes, 5xx, refus de quota) | erreur « passerelle injoignable » |
| Modèles | `/v1/models` | — |
| Applications | `catalog.json` (V16) | indisponible |
| Abonnements et quotas | `/v1/usage` (clé du cockpit uniquement) | — |
| Playground | `/v1/chat` (quota décompté) | — |
| Organisations | `/v1/admin/organization` (V21) : clés du tenant, applications, expirations | indisponible sans scope `admin:read` |
| Documents et RAG | `/v1/admin/documents` (V21, PostgreSQL + RLS) | indisponible en Ultra-Lite (pas de base) |
| File de travaux | `dsig_queue_depth` + `/v1/admin/jobs` (travaux actifs du tenant) | indisponible sans Valkey |
| Sécurité | `/v1/admin/security` : contrôles calculés sur l'état réel | indisponible sans scope `admin:read` |
| Audit | `/v1/admin/audit` (V21, métadonnées seules, `detail` jamais exposé) ; alimenté par l'ingestion, la purge et l'effacement (V22) | indisponible en Ultra-Lite |
| Configuration | `/v1/admin/config` (liste blanche : aucune URL, aucun chemin) | — |
| Infrastructure | `state/budget-*`, `state/inference-*`, `state/ovh-qualification-*` | « aucune preuve » |
| Sauvegardes | `backups/*.tar*`, `state/restore-*.json` | « aucune sauvegarde » |

Aucun indicateur n'est calculé ou simulé côté cockpit : ce qui n'a pas de source
réelle est affiché comme indisponible, avec la raison. Les API d'administration
(V21) sont en **lecture seule** et limitées au tenant de la clé du cockpit : la vue
multi-tenant et l'écriture (création de clés, plans) restent dans `scripts/keys.py`.

## Exécution

```bash
cd cockpit && npm ci && npm run build
GATEWAY_URL=http://127.0.0.1:18080 GATEWAY_KEY_FILE=../secrets/cockpit_key \
COCKPIT_TOKEN_FILE=../secrets/cockpit_token node dist-server/server/bff.js
```

Tests : `npx playwright test` (CI : passerelle réelle avec Ollama simulé, captures
des 13 écrans en artefact `cockpit-screenshots`). Non fait : déploiement du
cockpit sur le VPS (budget mémoire : ≈ 60 Mio pour Node, à intégrer).
