# Guide de migration OVH : Ultra-Lite V0.1 → version GitHub (Q04)

Script : `scripts/qualification/q04-migrate.sh` (idempotent), retour arrière :
`scripts/qualification/q04-rollback.sh`. **Aucun déploiement n'a été exécuté
par cette session** : la bascule exige votre autorisation (`CONFIRM=oui`).

## Ce qui est préservé

| Élément | Comment |
|---|---|
| Modèles téléchargés (8,8 Gio) | même nom de projet Compose (`-p dsig-ai-gateway`) ⇒ même volume `dsig-ai-gateway_models`, jamais recréé ni supprimé ; vérifié après bascule (`ollama list` ≥ 4 modèles, volume monté) |
| Volumes Docker | aucun `down`, `-v`, `volume rm` ni `prune` ; les volumes Enterprise (`pgdata`, `valkeydata`) ne sont créés qu'en `PROFILE=enterprise` |
| Secrets | `secrets/*` copiés avec `cp -p` (0600, propriétaire conservé) **sans écrasement** ; `01-bootstrap.sh` du dépôt ne régénère jamais un secret existant ; les clés V0.1 restent valides |
| Configuration | le répertoire V0.1 n'est pas modifié (sauf renommage de `docker-compose.yml`) ; copie intégrale dans `/home/ubuntu/dsig-ai-backups/pre-migration-<ts>/live` |
| Réseaux | mêmes réseaux du projet (`private` interne, `download`, `ingress`), définitions identiques |
| Applications DSIG | aucune action hors du projet `dsig-ai-gateway` ; vérification par le garde-fou et par Q06 |
| Images d'origine | ré-étiquetées `…:pre-migration-<ts>` pour le retour arrière |

## Levée de l'ambiguïté `compose.yaml` / `docker-compose.yml`

- **Fichier de référence : `compose.yaml`.** C'est celui que lit Docker Compose
  quand les deux existent, celui des conteneurs (label `config_files`) et celui
  du dépôt.
- `docker-compose.yml` n'a jamais servi : son volume `ollama_data` n'existe pas.
  Il est **renommé** en `docker-compose.yml.disabled-<ts>` (jamais supprimé).
  Le rollback le remet en place.
- Dans la release, toutes les commandes passent `-p dsig-ai-gateway -f compose.yaml`
  explicitement : aucune découverte implicite.

## Prérequis (budget mémoire mesuré, Q01 §7)

Avec 6 Gio disponibles et une réserve de 3 Gio :

- **Ultra-Lite avec `OLLAMA_MEM_LIMIT=2g`** : GO (pire cas 3 390 Mio restants) ;
  suffisant pour `qwen3:0.6b` et `bge-m3`, un modèle chargé à la fois ;
- Ultra-Lite avec la valeur par défaut `3g` : NO-GO ;
- Enterprise complet : **NO-GO** sur le VPS actuel (315 Mio restants) ; à
  qualifier sur un gabarit isolé ou après libération de mémoire.

## Procédure

```bash
cd /home/ubuntu/dsig-ai-gateway-q2/wt   # ou tout clone du dépôt contenant scripts/qualification
git fetch origin                        # TARGET_REF par défaut : origin/main (version déployée)

# 1. Plan (lecture seule) : inventaire, ambiguïté, budget, écarts de configuration
OLLAMA_MEM_LIMIT=2g bash scripts/qualification/q04-migrate.sh plan

# 2. (recommandé) sauvegarde chiffrée préalable : voir RESTAURATION.md
export BACKUP_GPG_RECIPIENT=<empreinte de la clé publique DSIG>

# 3. Migration : sauvegarde, release, images AVANT coupure, bascule, vérification
OLLAMA_MEM_LIMIT=2g CONFIRM=oui bash scripts/qualification/q04-migrate.sh apply

# 4. Contrôle a posteriori (rejouable à tout moment)
bash scripts/qualification/q04-migrate.sh verify
```

Étapes de `apply`, consignées dans `/home/ubuntu/dsig-ai-gateway-releases/migration.state`
(chaque étape faite est sautée à la relance) :

1. `backup` : copie 0700 du répertoire V0.1, `docker inspect` des conteneurs,
   liste des services en marche, étiquettes `pre-migration-<ts>` sur les images ;
   `q05-backup.sh` si `BACKUP_GPG_RECIPIENT` est défini ;
2. release : `git archive` du commit cible dans `…-releases/<sha>`, copie des
   secrets, `.env` (UID/GID du propriétaire de `keys.json`, `GATEWAY_TAG=<sha>`,
   `OLLAMA_MEM_LIMIT`, `OLLAMA_KEEP_ALIVE=5m`) ;
3. `images` : `01-bootstrap.sh`, `compose config -q`, `pull` (Ollama `0.40.21`
   figé) et `build` de la passerelle **avant** toute coupure ;
4. `compose-ambiguity` : renommage de `docker-compose.yml` ;
5. bascule : `stop_ai_services`, puis `up -d --no-build ollama gateway` depuis la
   release ; en Enterprise, `06-database.sh` puis le reste ;
6. vérification : `/healthz`, modèles et volume, `05-security.sh` du dépôt
   (401, 413, OpenAPI caché, Ollama non publié, non-root, 0600), `/readyz`,
   garde-fou ⇒ preuve `migration-verify-<ts>.json` ; **en cas d'échec, rollback
   automatique**.

Coupure prévue : arrêt V0.1 → `/readyz` OK, de l'ordre de la minute (images
préparées). **Non mesurée** tant que la migration n'a pas été exécutée.

## Retour arrière

```bash
CONFIRM=oui bash scripts/qualification/q04-rollback.sh
```

Il arrête les seuls services IA, remet les images `pre-migration-<ts>` sous leur
nom d'origine, remet `docker-compose.yml` en place, relance V0.1 depuis
`/home/ubuntu/dsig-ai-gateway/compose.yaml` (`--no-build`) et restaure l'état
d'avant (services **arrêtés** s'ils l'étaient). Aucun volume n'est supprimé :
les données Enterprise éventuellement créées restent disponibles pour une
nouvelle tentative.

## Vérifié à ce jour

- `plan` exécuté sur le VPS (lecture seule, aucune écriture) : résultats en
  Q01 §6–7 ;
- syntaxe, shellcheck et interdits : CI (`tests/qualification/test_q_static.py`) ;
- **non vérifié** : `apply` et `rollback` réels (exigent votre autorisation).
  À faire d'abord avec `PROFILE=ultra-lite`.
