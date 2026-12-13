# Décision GO / NO-GO

## Décision du 13 décembre 2026 (campagne G01–G30)

| Périmètre | Décision | Raison principale |
|---|---|---|
| Recette isolée de `main` (`8634c8a`) | **GO** | CI et pilotes Kora et scolaire verts sur l'image exacte |
| Version antérieure à #106 | **NO-GO** | `qwen3:4b` tué par manque de mémoire après quelques requêtes variées |
| Dates et montants du RAG acceptés sans relecture | **NO-GO** | 2 injections sur 48 suivies sans être détectées avec `qwen3:4b` |
| Production | **NO-GO** | pas de signature DSIG, de restauration sur le VPS, de client ni d'audit externe |
| `qwen3:4b` sur le VPS actuel | **NO-GO** | 7 808 Mio exigés, environ 5,9 Gio disponibles |
| `qwen3:1.7b` limité au documentaire | **décision DSIG** | 5 760 Mio exigés, bons résultats sur jeux synthétiques |
| `qwen3:0.6b` comme modèle de réponse | **NO-GO** | dates et dépenses trop souvent fausses |

Preuves, risques et prochaines actions : [rapport de campagne](CAMPAIGN-G01-G30.md).

## Décision du 9 décembre 2026, après qualification réelle sur le VPS

La décision précédente (V03–V10) reste consultable dans l'historique git de ce fichier.

La vague P01–P08 du 10 décembre obtient un **GO pour la recette isolée**
de l’API Business Quality et des pilotes documentaires. La promotion
commerciale et OVH reste **NO-GO**. La validation métier des deux SaaS, la
relecture des SHA critiques et la recette cible restent à réaliser.
[Résultats et preuves de la vague](handover/CODEX-20261210.md)

### Détail

| Périmètre | Décision | Raison principale |
|---|---|---|
| Production (PRD) de la passerelle IA | **NO-GO** | étape 2 non GO ; signature DSIG inexistante ; porte PRD refuserait |
| Profil Enterprise sur le VPS actuel | **NO-GO** | budget calculé 9 024 Mio pour 5,9–6,0 Gio disponibles |
| qwen3:0.6b comme modèle de réponse | **NO-GO** | runner 8–10/16 ; sur le VPS réponses parfois tronquées ou imprécises (exploitant) |
| Étape 1 de qualification OVH (lecture seule) | **exécutée : GO** (2026-12-09) | marge mémoire 143 Mio |
| Étape 2 (installation Ultra-Lite + inférence mesurée) | **exécutée : NO-GO** (2026-12-09) | technique PASS (installation, readiness, sécurité 8/8, 0 OOM) ; fonctionnel qwen3:1.7b **PARTIAL 21/24** (connaissance sans RAG) ; seuil non abaissé |
| Usage limité de qwen3:1.7b via la passerelle (extraction, traduction, calcul, classification) | **décision DSIG** | 18/18 sur ces cas au VPS ; jamais pour des questions de connaissance sans RAG |
| Pilote applicatif (Kora Finance ou Guinea Tender IA) en REC | **NO-GO** | non-régression fonctionnelle des SaaS non faite ; drapeaux V16 restent désactivés |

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

## Prouvé sur le VPS (2026-12-09, détail : `docs/QUALIFICATION.md`)

Installation Ultra-Lite `b8dee3c` et readiness réelle ; passerelle authentifiée :
qwen3:1.7b 21/24, médiane 3,1 s, pic 1 879 / 2 048 Mio, 0 OOM ; sécurité HTTP 8/8 ;
conteneurs SaaS inchangés. Exploitant (installation V0.1) : qwen3:0.6b 10/10
techniques, BGE-M3 1 024 dimensions opérationnel.

## Ce qui n'est pas prouvé

Non-régression fonctionnelle des SaaS ; coexistence avec les SaaS
DSIG en charge réelle ; envoi Telegram ; publication GHCR ; signature avec la clé
DSIG ; restauration sur le VPS ; toute donnée client réelle.

## Constats bloquants issus de l'audit indépendant (Q01, accès réel au VPS)

- Pas de swap ; **OOM global le 2026-12-07** → réserve portée à 3 Gio (fait, PR #25).
- `docker-compose.yml` orphelin sur le VPS : démarrerait un Ollama vide → à retirer par l'exploitant.
- `ollama/ollama:latest` en service sur le VPS ; le dépôt fige 0.40.21.

## Décisions attendues de DSIG

1. Fournir `config/saas-endpoints.txt` (URLs de santé des SaaS) pour la non-régression
   fonctionnelle ; décider de l'usage limité de qwen3:1.7b ; un seul intervenant à la fois
   sur le projet Compose `dsig-ai-gateway` du VPS.
2. Créer la clé de signature cosign et le secret `COSIGN_PRIVATE_KEY` (`docs/DELIVERY.md`).
3. Choisir le premier pilote (Kora Finance ou Guinea Tender IA).
4. Valider juridiquement RGPD/DPIA et la loi guinéenne citée (`docs/RGPD.md`).
5. Fusionner `integration/v11-v20` dans `main` (PR de promotion).
