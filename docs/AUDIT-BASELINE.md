# Audit de référence (Phase 0) — 2026-12-08

Audit réalisé depuis le poste de développement. **Aucun accès au VPS** n'a été
utilisé : tout ce qui concerne l'état réel du serveur est marqué *non vérifié*
et doit être confirmé avec `scripts/00-audit-vps.sh` (lecture seule).

## 1. Dépôt

| Élément | Constat |
|---|---|
| Dépôt GitHub `skaba89/dsig-ai-gateway` | **N'existait pas.** Créé en privé le 2026-12-08 ; V0.1 importée sans modification (commit `91f891c`). |
| Gestion de versions antérieure | Aucune : dossier local `Downloads/DSIG-AI/dsig-ai-gateway` + `dsig-ai-gateway-recette.zip` (identiques, 14 fichiers, 7 Ko). |
| Scripts V0.2 / V0.3 | **Introuvables** sur le poste. Le README V0.1 indique que 06-09 et 11-13 « restent à développer ». |
| PR ouvertes / CI | Aucune (pas de dépôt, pas de workflow). |

## 2. Code V0.1 (état avant campagne)

| Fonction | État | Preuve |
|---|---|---|
| Proxy `/v1/chat` vers Ollama, clé Bearer | Complet (prototype) | `app/main.py` V0.1 |
| `/healthz` | Complet mais **ne vérifie pas Ollama** | renvoie `ok` même modèle absent |
| Limite 1 inférence / 5 s par clé | Partiel (mémoire process, 429 immédiat) | |
| Clés | En clair sur disque, relues à chaque requête | `secrets/keys.json` |
| Conteneur passerelle | **root** (pour lire le fichier 0600) | README V0.1 |
| Image Ollama | **Flottante** `ollama/ollama:latest` | `compose.yaml` |
| Tests automatisés | **Aucun** (smoke test manuel 14) | |
| PostgreSQL, Redis, OCR, RAG, ML, voix, vision, quotas, audit | **Absents** | |

## 3. Défauts bloquants trouvés

1. `00-preflight.sh` exige **≥ 8 Gio de RAM disponible** ; le VPS en a ~5,6-5,9 Gio
   → `02-infrastructure.sh` s'arrête systématiquement. Le socle a donc
   probablement été lancé hors scripts (à confirmer).
2. `mem_limit: 6g` pour Ollama **supérieur à la RAM disponible** du VPS : risque
   de pression mémoire sur les autres applications DSIG.
3. Modèle par défaut `qwen3:1.7b` alors que la mission qualifie d'abord `qwen3:0.6b`.
4. `/healthz` ne prouve pas la disponibilité du modèle (déclaration « FastAPI a
   répondu » ≠ « Ollama et modèle opérationnels »).

## 4. Ressources

| Ressource | VPS (déclaré, non vérifié) | Poste de développement (mesuré) |
|---|---|---|
| CPU | 6 vCPU AVX2 | — |
| RAM | 11,4 Gio, ~5,6-5,9 disponibles | 11,8 Go, **3,2 Go libres** |
| Disque | ~60 Gio libres | 16,7 Go libres |
| GPU | aucun | — |
| Docker | présent | Docker Desktop installé mais arrêté |

Conséquence : les tests PostgreSQL/Valkey s'exécutent **en CI GitHub Actions**
(conteneurs de service), pas sur le poste (mémoire insuffisante) ni sur le VPS
(interdit sans autorisation).

## 5. Ollama et modèles — NON VÉRIFIÉ

Impossible sans accès VPS. Commande à exécuter par l'exploitant :

```bash
bash scripts/00-audit-vps.sh > audit-$(date +%F).txt 2>&1
```

## 6. Baseline de tests

| Suite | Avant | Après fondation |
|---|---|---|
| Unitaires | 0 | voir CI (`quality`) |
| Intégration PG/Valkey | 0 | lots V03/V04 |
| Qualification modèle réel | smoke manuel | `scripts/14-qualification.sh` (à exécuter sur VPS) |
