# Q01 — Audit indépendant (2026-12-08)

Auditeur : session Claude 2 (qualification indépendante), branche
`feature/ovh-independent-qualification`, worktree isolé
(`/home/ubuntu/dsig-ai-gateway-q2/wt`). Audit **en lecture seule** : aucune
action sur `main`, sur les branches de la session 1 ou sur les conteneurs.
Preuve brute reproductible : `scripts/qualification/q01-audit.sh` →
[`evidence/audit-q01-*.md`](evidence/).

## 1. Branches et pull requests

| Branche | Rôle | État au moment de l'audit |
|---|---|---|
| `main` (`cba0024`) | référence | V03–V10 fusionnés (PR #13) ; CI `ci` + `integration` vertes |
| `integration/v11-v20` | intégration session 1 | = `integration/v03-v10` + 2 commits ; CI verte |
| `feature/v11-v20-foundation` | session 1, PR #14 ouverte | contrats admin, quotas, métriques ; CI verte |
| `feature/v11-ovh-qualification` | session 1, lot V11-A | apparue pendant l'audit ; pas de PR |
| `feature/v11-model-router`, `feature/v12-quotas-billing` | session 1 | `v12` : job `integration` **en échec** au moment de l'audit |
| `feature/ovh-independent-qualification` | **cette session** | nouveaux fichiers uniquement sous `*/qualification/` |

**Propriété des fichiers.** La session 1 réserve (`docs/OWNERSHIP.md` sur sa
branche) `scripts/2*.sh`, `docs/DEPLOY-OVH.md` (V11-A), `scripts/18-*.sh`,
`docs/PRA.md` (V18) et `docs/QUALIFICATION*.md` (V20). Cette branche ne touche
**aucun** fichier existant : elle n'ajoute que `scripts/qualification/`,
`tests/qualification/` et `docs/qualification/`. Aucun conflit de fusion n'est
possible avec les branches de la session 1 (vérifié par
`git diff --stat` sur chaque branche).

## 2. CI/CD

- `ci.yml` : ruff, bandit (`app`, `ml`), tests unitaires (`tests/` sauf `ml` et
  intégration), OpenAPI à jour, image ML, pip-audit, licences, gitleaks,
  shellcheck (`scripts/*.sh` seulement, **pas les sous-dossiers**), compose
  config, absence d'image `:latest`, Trivy, smoke conteneur non-root.
- `integration.yml` : PostgreSQL/pgvector + Valkey + Tesseract réels ; refuse
  tout test ignoré.
- Les tests de `tests/qualification/` sont collectés par le job
  `lint + sast + unit` ; le shellcheck de `scripts/qualification/*.sh` y est
  exécuté par `test_q_static.py::test_shellcheck` (shellcheck préinstallé sur
  `ubuntu-24.04`).
- **Écart** : les actions sont épinglées par **tag** (`@v7.0.1`), pas par SHA
  (11 occurrences). Un tag réécrit en amont modifierait la CI sans revue.

## 3. Sécurité : corrections existantes vérifiées

Voir [SECURITE.md](SECURITE.md). En résumé : passerelle non-root, en lecture
seule, `cap_drop: ALL`, liée à `127.0.0.1` ; Ollama sans port publié sur
le réseau `internal` ; clés hachées (format v2), format V0.1 toujours
accepté ; `/metrics` (nouveau, session 1) protégé par le scope `metrics:read`.

## 4. Divergences

| Comparaison | Commits seulement à gauche / à droite |
|---|---|
| `main` … `integration/v03-v10` | 3 / 0 (merges de promotion) |
| `main` … `integration/v11-v20` | 3 / 2 |
| `main` … `feature/v11-v20-foundation` | 3 / 1 |
| `main` … `feature/v11-model-router` | 3 / 3 |
| `main` … `feature/v11-ovh-qualification` | 3 / 2 |

`feature/v11-model-router` et `feature/v12-quotas-billing` reprennent les
modifications de la fondation (mêmes `quota.py`, `metrics.py`,
`routers/*.py`, `openapi.json`) : **empilées**, elles doivent être fusionnées
**après** la PR #14, sinon conflits sur `routers/chat.py`, `rag.py`,
`documents.py`, `jobs.py` et `docs/openapi.json` (régénérable).

## 5. Contrats API

Comparaison automatisée de `docs/openapi.json` (`main` contre chaque branche
de la session 1) : **aucune route supprimée, aucun champ supprimé, aucun
nouveau champ requis, aucun type modifié**. Ajouts seulement : `GET /metrics`
(fondation), `GET /v1/models` (routeur), `GET /v1/usage` (quotas). Les
évolutions sont rétrocompatibles pour les SDK et les applications DSIG.

## 6. Installation réellement en service sur le VPS

| Constat | Détail | Gravité |
|---|---|---|
| Installation hors git | `/home/ubuntu/dsig-ai-gateway` = copie V0.1 « recette », pas un clone | moyenne (traçabilité) |
| **Ambiguïté compose** | `compose.yaml` (utilisé : label `config_files` des conteneurs) **et** `docker-compose.yml` (jamais utilisé : son volume `dsig-ai-gateway_ollama_data` n'existe pas). Lancer `docker compose -f docker-compose.yml up` démarrerait un **Ollama vide** publié sur `127.0.0.1:11434`, avec 6 Gio et 4 CPU | **haute** |
| Image flottante | `ollama/ollama:latest` (8,63 Go) ; le dépôt fige `0.40.21` | moyenne |
| Services IA arrêtés | `ollama` et `gateway` : `Exited (0)` à 19:54:13 UTC (arrêt propre, pas d'OOM), politique `restart: "no"` | information |
| Limites V0.1 | Ollama `mem_limit 1792m`, `cpus 1.0` : **qwen3:4b (2,33 Gio) ne peut pas y être chargé** | bloquant pour 4B |
| Modèles | volume `dsig-ai-gateway_models` 8,8 Gio : qwen3:0.6b 0,49 ; bge-m3 1,08 ; qwen3:4b 2,33 ; qwen3:8b 4,87 Gio | — |
| Secrets | `secrets/keys.json` 0600, propriétaire UID 1000 (= `DSIG_UID` du dépôt), format V0.1 accepté par le dépôt | conforme |

## 7. Ressources du VPS (mesurées)

- 6 vCPU AVX2, 11,4 Gio, **pas de swap**, ~5,9 Gio disponibles au repos (IA arrêtée).
- **6 OOM noyau depuis le démarrage**, dont un **OOM global le 2026-12-07 à 19:23**
  (processus `chrome-headless` d'un conteneur disparu tués pendant une
  allocation de `kora-postgres`) et un OOM de cgroup à 11:04 (python 2 Gio).
  La réserve de 3 Gio et le garde-fou sont donc justifiés par l'historique.
- Budget mémoire calculé par `q04-migrate.sh plan` :

| Configuration cible | Pire cas restant | Verdict (réserve 3 072 Mio) |
|---|---|---|
| Ultra-Lite, `OLLAMA_MEM_LIMIT=3g` (défaut du dépôt) | 2 366 Mio | **NO-GO** |
| Ultra-Lite, `OLLAMA_MEM_LIMIT=2g` | 3 390 Mio | GO |
| Enterprise (Postgres + Valkey + worker + Ollama 3g) | 315 Mio | **NO-GO** |
| qwen3:4b (besoin estimé 3,3 Gio) | < 2 100 Mio | **NO-GO sur ce VPS** |

## 8. Risques de régression identifiés

1. **Garde-fou V11-A sous-dimensionné** : `scripts/membudget.py` (session 1)
   fixe la réserve à `max(1 Gio, 10 % RAM)` ≈ **1,14 Gio**, en dessous des
   **3 Gio** exigés. Réglable sans changer de code : `DSIG_RESERVE_MIN_MIB=3072`.
   À corriger par la session 1 (propriétaire du fichier) ; non modifié ici.
2. **Deux garde-fous concurrents** si le timer V11-A (`dsig-ai-watchdog`, 15 s)
   et celui de cette branche sont installés ensemble : n'en activer **qu'un**
   en permanence (recommandation : celui de V11-A, une fois la réserve portée
   à 3 Gio) ; `vps_guard.py watch` reste l'outil des sessions de mesure.
3. `OLLAMA_MEM_LIMIT=3g` par défaut dans `compose.yaml` : voir budget ci-dessus.
4. Migration : l'image passerelle change de nom (`dsig-ai-gateway-gateway` →
   `dsig-ai-gateway:<tag>`) et passe en non-root ; les clés V0.1 restent valides.
5. Branches empilées V11/V12 : ordre de fusion à respecter (§4).
6. Aucune protection de branche : voir SECURITE.md.
