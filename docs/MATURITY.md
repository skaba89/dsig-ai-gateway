# Matrice de maturité (2026-12-08)

## Échelle (fondée sur la preuve, pas sur la quantité de code)

| Niveau | Signification |
|---|---|
| 0 | rien |
| 25 | conçu / contrat écrit |
| 50 | implémenté + tests unitaires |
| 70 | testé en CI contre des services réels (PostgreSQL, Valkey, Tesseract…) |
| 85 | qualifié sur l'environnement cible (VPS ou gabarit identique), mesures archivées |
| 95 | en production, supervisé, sauvegardes restaurées avec succès |
| 99 | 95 + validation par un client réel + audit externe |

## Score par objectif

| Objectif | Score | Justification | Pour monter d'un niveau |
|---|---|---|---|
| Socle Ultra-Lite (auth, limites, readiness, scripts) | **70** | CI : build, smoke conteneur non-root, 401/503 réels | exécuter 02→14 sur le VPS (85) |
| Inférence locale Qwen3 0.6B | **10** | scripts prêts ; **jamais exécuté** ; modèle non vérifié | `03-models.sh` + `14-qualification.sh` |
| V03 PostgreSQL, RLS, migrations | **70** | 21 tests PostgreSQL réels | gabarit isolé + test de restauration |
| V04 File, worker, cache | **70** | 22 cas Valkey réels, concurrence | coupure Valkey/redémarrage AOF en isolé |
| V05 Documents / OCR | **60** | Tesseract réel en CI ; pas de vrais scans ; pas d'OCR asynchrone ; PaddleOCR absent | corpus réel DSIG + stockage V05.2 |
| V06 RAG | **55** | chaîne + isolation prouvées ; embedding et LLM simulés | BGE-M3 mesuré + évaluation rappel@k sur corpus annoté |
| V07/V10 ML | **50** | 14 tests, données **synthétiques** | données client réelles + validation métier |
| V08/V09 Voix, vision | **25** | contrats et critères seulement | mesures en environnement isolé |
| Sécurité / DevSecOps | **70** | gates automatiques, Trivy, gitleaks, pip-audit, licences | test d'intrusion externe |
| Intégrations DSIG | **30** | contrats + SDK testé ; aucune application connectée | pilote Guinea Tender IA ou Kora |
| Exploitation (sauvegarde, rollback, restauration) | **35** | scripts écrits et vérifiés (shellcheck) ; **jamais exécutés** ; pas de test de restauration | exercice de restauration chronométré |
| Licences commerciales | **65** | contrôle automatique Python ; modèles « déclarés » | validation juridique DSIG des modèles exacts |

## Score global : **51 / 100**

Moyenne simple des 12 objectifs (610 / 12 ≈ 51).

La cible de 99/100 n'est **pas** atteignable sans exécution sur le VPS, données
réelles et validation client : aucun objectif ne dépasse 70 car **rien n'a été
qualifié sur l'environnement cible** pendant cette campagne.
