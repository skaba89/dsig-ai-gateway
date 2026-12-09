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
| Cockpit | `/readyz` et `/metrics` (requêtes, 5xx, quotas, tokens de réponse, latences et disjoncteurs) | message de mode dégradé pour une passerelle non prête, ou état d'indisponibilité des métriques |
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

Le cockpit agrège les mesures exposées par la passerelle. Les mesures
indisponibles affichent la raison. Les API d'administration
(V21) sont en **lecture seule** et limitées au tenant de la clé du cockpit : la vue
multi-tenant et l'écriture (création de clés, plans) restent dans `scripts/keys.py`.

### Latences et accessibilité

Le tableau de bord relève les histogrammes réels des requêtes HTTP et des
inférences de chat réussies à chaque ouverture et sur « Actualiser ». Le BFF
additionne les compteurs d'une même borne. Pour P50, P95 et P99, il affiche la
borne supérieure observée ou un dépassement de la dernière borne finie.
Les compteurs et les observations couvrent l'instance depuis son démarrage.
Les lignes sans observation affichent « Aucune mesure ».

Le lien de contournement « Aller au contenu » est visible au focus. Sur écran
étroit, la navigation se compacte et les tableaux larges défilent à l'intérieur
de leur région, accessible au clavier.

## Exécution

```bash
cd cockpit && npm ci && npm run build
GATEWAY_URL=http://127.0.0.1:18080 GATEWAY_KEY_FILE=../secrets/cockpit_key \
COCKPIT_TOKEN_FILE=../secrets/cockpit_token node dist-server/server/bff.js
```

Après compilation, `npm run test:metrics` vérifie les bornes, le dépassement
de la dernière borne et les histogrammes incomplets. `npx playwright test`
parcourt les 13 écrans contre une passerelle réelle avec Ollama simulé.
L'artefact CI `cockpit-screenshots` inclut les vues desktop, tablette et mobile
du tableau de bord ainsi que le tableau des modèles défilé au clavier.
Le déploiement sur le VPS reste à qualifier, avec un budget d'environ 60 Mio
pour Node.
