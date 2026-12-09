# Décision GO / NO-GO (2026-12-09, après V11–V20)

La décision précédente (V03–V10) reste consultable dans l'historique git de ce fichier.

## Décision

| Périmètre | Décision | Raison principale |
|---|---|---|
| Production (PRD) de la passerelle IA | **NO-GO** | aucune qualification sur le VPS ; signature DSIG inexistante ; porte PRD refuserait |
| Profil Enterprise sur le VPS actuel | **NO-GO** | budget calculé 9 024 Mio pour 5,6–5,9 Gio disponibles |
| qwen3:0.6b comme modèle de réponse | **NO-GO** | 8 à 10 cas sur 16 en français (calcul, capitale, sentiment faux) |
| Étape 1 de qualification OVH (lecture seule) | **GO** sur décision de l'exploitant | ne démarre rien, ne modifie rien |
| Étape 2 (installation Ultra-Lite + inférence mesurée) | **GO conditionnel** | seulement si `OLLAMA_MEM_LIMIT=2g`, `AI_MODEL=qwen3:1.7b`, budget GO **mesuré sur le VPS** (≥ 5 760 Mio), un seul garde-fou actif, accord DSIG |
| Pilote applicatif (Kora Finance ou Guinea Tender IA) en REC | **NO-GO** tant que l'étape 2 n'est pas GO | drapeaux V16 restent désactivés |

## Ce qui est prouvé (CI, runner GitHub — pas le VPS)

- Passerelle, routeur, quotas, SDK, adaptateurs, cockpit, sauvegarde/restauration :
  CI verte sur `7c1b6db` (unitaires 193 + 7 tests bash Linux, 63 tests d'intégration réels,
  contrat SDK, Playwright, restauration isolée).
- Inférence réelle Ollama 0.40.21 sur runner (2 vCPU, 7 932 Mio) :

| Modèle | Réussite (8 cas × 2) | Latence médiane | Pic Ollama | OOM |
|---|---|---|---|---|
| qwen3:0.6b | 8/16 puis 10/16 | 0,42 s | — | 0 |
| qwen3:1.7b (limite 2 Gio) | 14/16 (deux fois) | 1,12 s | 1 830 Mio (89 % de la limite) | 0 |

  Le seul échec de 1.7B est la capitale de la Guinée : **aucune question de
  connaissance sans RAG**.

## Ce qui n'est pas prouvé

Exécution sur le VPS ; latence et mémoire sur le VPS ; coexistence avec les SaaS
DSIG en charge réelle ; envoi Telegram ; publication GHCR ; signature avec la clé
DSIG ; restauration sur le VPS ; toute donnée client réelle.

## Constats bloquants issus de l'audit indépendant (Q01, accès réel au VPS)

- Pas de swap ; **OOM global le 2026-12-07** → réserve portée à 3 Gio (fait, PR #25).
- `docker-compose.yml` orphelin sur le VPS : démarrerait un Ollama vide → à retirer par l'exploitant.
- `ollama/ollama:latest` en service sur le VPS ; le dépôt fige 0.40.21.

## Décisions attendues de DSIG

1. Autoriser l'étape 1 puis, si GO, l'étape 2 sur le VPS (commandes : `docs/DEPLOY-OVH.md`).
2. Créer la clé de signature cosign et le secret `COSIGN_PRIVATE_KEY` (`docs/DELIVERY.md`).
3. Choisir le premier pilote (Kora Finance ou Guinea Tender IA).
4. Valider juridiquement RGPD/DPIA et la loi guinéenne citée (`docs/RGPD.md`).
5. Fusionner `integration/v11-v20` dans `main` (PR de promotion).
