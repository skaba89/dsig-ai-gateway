# Matrice de maturité

Mise à jour le 13 décembre 2026 : **66/100**, voir [la campagne G01–G30](CAMPAIGN-G01-G30.md).
Les lignes non modifiées gardent leurs preuves d'origine.

Référence : `integration/v11-v20` au commit `7c1b6db` — CI `ci` (48199039760),
`integration` (48199039856), `backup-restore` (48199039754) **vertes**.

## Échelle (fondée sur la preuve, pas sur la quantité de code)

| Niveau | Signification |
|---|---|
| 0 | rien |
| 25 | conçu / contrat écrit |
| 50 | implémenté + tests automatisés (doublures pour les services externes) |
| 70 | testé en CI contre des services réels (PostgreSQL, Valkey, Tesseract, Ollama…) |
| 85 | qualifié sur l'environnement cible (VPS OVH), mesures archivées |
| 95 | en production, supervisé, sauvegardes restaurées avec succès |
| 99 | 95 + validation par un client réel + audit externe |

Un runner GitHub n'est **pas** l'environnement cible : rien ne dépasse 70.

## Score par objectif

| Objectif | Avant | Maintenant | Preuve | Pour monter d'un niveau |
|---|---|---|---|---|
| Socle Ultra-Lite (auth, limites, readiness, scripts) | 70 | **85** | **sur le VPS** (2026-12-09) : installation et readiness réelle, sécurité HTTP 8/8, fenêtre E **19/19** (401/403 par scope, 413, 422 sans écho, corrélation, mode dégradé 503 sans Ollama, reprise en 2 s), non-régression SaaS **9 URL réelles** PASS, 0 OOM (`docs/OVH-E01-E15.md`) | production supervisée (95) |
| Inférence locale (Qwen3) | 10 | **70** | **sur le VPS** via la passerelle authentifiée : qwen3:1.7b **21/24**, médiane 3,1 s, pic 1 879 / 2 048 Mio, 0 OOM ; exploitant : qwen3:0.6b 10/10 techniques (16 s, 7–8 tokens/s), BGE-M3 opérationnel ; fonctionnel PARTIAL (connaissance sans RAG) | RAG cité sur le VPS + validation métier |
| V03 PostgreSQL, RLS, migrations | 70 | **70** | 63 tests d'intégration réels ; chaîne 0001→0004 testée (une tête) | restauration sur gabarit cible |
| V04 File, worker, cache | 70 | **70** | inchangé | coupure Valkey en isolé |
| V05/V23 Documents / OCR | 60 | **70** | CI avec Tesseract et trois formats. 42 documents et 138 champs par format. F1 des champs de 0,9928 sur scan, 1,0 sur PDF texte et DOCX, avec le corpus synthétique. [Artefact documentaire](https://github.com/skaba89/dsig-ai-gateway/actions/runs/48362816828) | corpus DSIG indépendant et qualification cible |
| V06 RAG | 55 | **70** | BGE-M3 et qwen3:1.7b réels sous 2 Gio (run 48231583485) : rappel@3 0,972, MRR@5 0,959 ; réponses 6/6 citées, hors corpus 4/4 refusé ; pic 1 831 Mio, 0 OOM ; corpus **synthétique** annoté (`docs/RAG-EVAL.md`) | même mesure sur le VPS + corpus DSIG réel annoté |
| V07/V10 ML | 50 | **50** | données synthétiques uniquement | données client + validation métier |
| V08/V09 Voix, vision | 25 | **25** | contrats seulement | mesures isolées |
| Sécurité / DevSecOps | 70 | **70** | + rotation de clés à expiration, rôles, rétention, SBOM, chaîne de signature cosign vérifiée | test d'intrusion externe |
| Intégrations DSIG | 30 | **45** | adaptateurs V16 testés contre la passerelle réelle (Kora idempotent, drapeaux, mode dégradé) ; **aucune application connectée** | pilote Kora ou Guinea Tender en REC |
| Exploitation (sauvegarde, restauration, retour arrière) | 35 | **70** | sauvegarde chiffrée age + empreinte, archive altérée refusée, restauration isolée **RTO 1,7 s** (runner, 1 000 docs synthétiques) | restauration chronométrée sur le VPS |
| Licences commerciales | 65 | **70** | pip et **npm** contrôlés en CI, bloquants (`scripts/check_npm_licences.py`) | validation juridique |
| V11 Routeur de modèles | — | **80** | 14 tests ; **sur le VPS** : registre `/v1/models` (moteur up, installé/activé par modèle), modèle par défaut, qwen3:8b refusé (400 `model_not_allowed`) sans chargement | repli et disjoncteur exercés sur le VPS (85) |
| V12 Quotas et facturation | — | **70** | réservation atomique Lua contre Valkey réel : 40 appels concurrents, limite 7 → exactement 7 ; remboursements | charge réelle en REC |
| V14 Cockpit | — | **70** | Playwright navigateur → BFF → passerelle, **deux profils** : Ultra-Lite, et Enterprise contre **PostgreSQL et Valkey réels** (document ingéré, travail soumis, ligne d'audit et compteurs de quota relus à l'écran, 4/4 sans test ignoré) ; 13 écrans sur sources réelles ; modèle et embedding simulés (mesurés par `rag-eval`) | déploiement sur le VPS |
| V15 SDK Python / TypeScript | — | **70** | contrat contre l'application réelle ; TS bout en bout ; types générés et vérifiés | publication + adoption par une application |
| V17 Observabilité | 50 | **70** | Prometheus et Alertmanager réels en CI : alerte déclenchée puis retour à la normale, API Telegram simulée (#111, run 49095185037) | Prometheus réel sur le VPS, envoi Telegram vérifié |
| V27 Workflows et gouvernance des approbations | — | **70** | PR #56 (`2d1c4b7`) : audit PostgreSQL durable d'abord, puis Valkey ; annulation durable restaurée après une perte de Valkey ; `TRUNCATE` du journal refusé ; séparation des responsabilités ; 12 tests d'intégration contre PostgreSQL et Valkey réels ; relecture indépendante de chaque SHA (`docs/QUALIFICATION.md`) | consommateur d'événements, planificateur et routes raccordés, puis qualification sur le VPS |
| V19 Livraison (GHCR, signature, porte) | — | **50** | images, Trivy, SBOM, signature/vérification réelles (registre jetable) ; porte testée ; **aucune publication réelle** | clé DSIG + première version publiée + REC |
| V31 Contrôles métier déterministes | — | **70** | moteur interne et décisions persistantes testés en CI avec PostgreSQL. [Intégration exacte après #72](https://github.com/skaba89/dsig-ai-gateway/actions/runs/48392989599) | API et SDK relus, intégrations SaaS avec contrôle et décision, puis recette cible |

## Score au 13 décembre 2026

**66 / 100** (1 315 / 20 = 65,75). Avant : 65 (1 295 / 20 = 64,75).

Seule l'observabilité change, de 50 à 70 : la chaîne d'alerte tourne désormais en CI avec de vrais Prometheus et
Alertmanager. Les autres lots corrigent des défauts ou renforcent des preuves à niveau égal, sans point ajouté.
La note d'inférence (70) vient de `qwen3:1.7b` mesuré sur le VPS. Elle ne vaut pas pour `qwen3:4b`, modèle par
défaut actuel, qui n'y tient pas.

Les objectifs 75 à 99 restent hors d'atteinte sur runner : 85 exige le VPS, 95 la production supervisée,
99 un client réel et un audit externe.

## Score au 10 décembre 2026

**65 / 100** (1 295 / 20 = 64,75). Base officielle sur `main` au début de la
vague, **64 / 100** (1 215 / 19 = 63,9). Le recalcul reprend les objectifs, la
moyenne et les preuves de la grille existante. Il ajoute dix points à
l’objectif documentaire et compte le moteur interne V31 au niveau 70.

L’admission séquentielle V22, le RAG vectoriel V24, le SDK et la file hors
ligne V28, le cockpit V29 ainsi que les restaurations V30 ont des preuves de
non-régression sur runner. Leur couverture complète sur la cible reste à
qualifier. Les adaptateurs V25–V26 et les pilotes P03–P04 n’établissent pas les
parcours métier inter-applications complets. La qualification de la file V28
porte sur le serveur TypeScript. Elle ne couvre pas la synchronisation PWA.

Les mesures et limites sont détaillées dans [le rapport de transfert](handover/CODEX-20261210.md).

Après V27 (#56, 2026-12-09) : V27 a été ajouté à 70. Ce niveau correspond à des tests en CI
contre des services réels : rien n'a été exécuté sur le VPS. Le score global ne change pas.
Avant : 64 (1 145 / 18). Les lots V25–V26 et V28 sont couverts par les objectifs
d’intégration et de SDK existants. Leur qualification métier reste à compléter.
Aucune note n'est attribuée sans preuve.

Après la fenêtre E du 2026-12-09 (VPS) : socle 80 → 85, routeur 70 → 80. Avant : 63.

Après V22 (2026-12-09) : cockpit 50 → 70 (e2e Enterprise contre PostgreSQL et Valkey réels). Avant : 62 (1 110 / 18).

Après la qualification VPS du 2026-12-09 : socle 70 → 80, inférence 55 → 70
(qualification **technique** ; aucune qualification métier). Avant : 60.

Après V21 (2026-12-09) : V06 55 → 70, Licences 65 → 70. Avant : 59 (1 065 / 18).

Sur les 12 objectifs de la campagne V03–V10 seuls : 725 / 12 ≈ **60** (contre 51).

## Pourquoi ni 85 ni 99

- **85** exige une qualification complète sur le VPS OVH. Le socle et l'inférence y
  sont qualifiés techniquement (2026-12-09), mais l'étape 2 reste NO-GO (fonctionnel
  PARTIAL 21/24), la non-régression fonctionnelle des SaaS n'est pas faite et la
  marge mémoire ne dépasse pas 250 Mio.
- **99** exige production supervisée, client réel et audit externe : aucun test ne le remplace.
