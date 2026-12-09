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
| File de travaux | `dsig_queue_depth` (métriques) | liste : indisponible (pas d'API) |
| Infrastructure | `state/budget-*`, `state/inference-*`, `state/ovh-qualification-*` | « aucune preuve » |
| Sauvegardes | `backups/*.tar*`, `state/restore-*.json` | « aucune sauvegarde » |
| Organisations, Documents/RAG, Sécurité, Audit, Configuration | **aucune API** | **indisponible** (raison affichée) |

Aucun indicateur n'est calculé ou simulé côté cockpit : ce qui n'a pas de source
réelle est affiché comme indisponible. Les cinq écrans indisponibles exigent des
API d'administration à construire (programme suivant).

## Exécution

```bash
cd cockpit && npm ci && npm run build
GATEWAY_URL=http://127.0.0.1:18080 GATEWAY_KEY_FILE=../secrets/cockpit_key \
COCKPIT_TOKEN_FILE=../secrets/cockpit_token node dist-server/server/bff.js
```

Tests : `npx playwright test` (CI : passerelle réelle avec Ollama simulé, captures
des 13 écrans en artefact `cockpit-screenshots`). Non fait : déploiement du
cockpit sur le VPS (budget mémoire : ≈ 60 Mio pour Node, à intégrer).
