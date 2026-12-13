# DSIG AI Gateway

Passerelle IA souveraine, auto-hébergée, CPU-first. **Aucun fournisseur IA
payant, aucun repli vers une API commerciale, aucun secret externe.**

> État : prototype en cours de durcissement. Rien n'est qualifié pour la
> production. Voir `docs/AUDIT-BASELINE.md` et `docs/MATURITY.md`.

## Profils

| Profil | Fichiers | Services |
|---|---|---|
| Ultra-Lite | `compose.yaml` | ollama (`qwen3:4b-q4_K_M`), gateway |
| Enterprise (non qualifié) | `compose.yaml` + `compose.enterprise.yaml` | + PostgreSQL/pgvector, Valkey |

Le modèle par défaut exige **7 808 Mio** de mémoire disponible (`docs/DEPLOY-OVH.md`). Le VPS
actuel n'en a pas autant : le préflight y refuse l'installation, c'est voulu.

## Installation (sur le serveur, par l'exploitant)

```bash
bash scripts/00-audit-vps.sh        # lecture seule, à faire en premier
bash scripts/02-infrastructure.sh   # préflight + bootstrap idempotent + Ollama
bash scripts/03-models.sh           # télécharge qwen3:4b-q4_K_M (Apache-2.0, limite Ollama 4 Gio)
bash scripts/04-gateway.sh          # exige /readyz (modèle réellement chargeable)
bash scripts/14-qualification.sh    # sécurité + inférence réelle, rapport JSON
```

Mise à jour : `scripts/11-update.sh` (sauvegarde + rollback automatique).
Retour arrière : `scripts/12-rollback.sh`. Sauvegarde : `scripts/10-backup.sh`.
Profil Enterprise : préfixer par `PROFILE=enterprise`.

Garanties des scripts : idempotents, secrets existants jamais régénérés,
aucun `docker volume rm`, aucun `docker system prune`, aucune action sur les
autres projets Compose, aucune modification de Caddy/DNS/pare-feu.

### Migration depuis V0.1

1. `bash scripts/10-backup.sh`
2. Les clés V0.1 restent valides telles quelles. Pour ne plus les garder en
   clair : `python3 scripts/keys.py migrate` (conserve les clés distribuées).
3. Si `keys.json` appartient à root : `sudo chown $(id -u):$(id -g) secrets/keys.json`
   (la passerelle ne tourne plus en root).
4. Le modèle par défaut est `qwen3:4b-q4_K_M`. Pour en choisir un autre, ajouter
   `AI_MODEL` et `AI_ALLOWED_MODELS` dans `.env` ; un `.env` existant n'est jamais réécrit,
   vérifier donc qu'il ne contient plus `qwen3:0.6b`.

## Clés d'accès

`python3 scripts/keys.py add <tenant> <app> chat` — la clé n'est affichée
qu'une fois. **Une clé ne doit jamais être placée dans un frontend** : seul le
backend de l'application DSIG l'utilise.

## Développement

```bash
uv venv -p 3.12 .venv && uv pip install -p .venv -r app/requirements-dev.txt
.venv/bin/python -m pytest -q
```

Outils facultatifs pour les assistants de code (Claude Code, Codex, Cursor) : `dev-accelerator/`.

Documentation : `docs/CONTRACTS.md` (API et données), `docs/OWNERSHIP.md`
(lots et propriété), `docs/LICENSES.md`, `docs/openapi.json`.
