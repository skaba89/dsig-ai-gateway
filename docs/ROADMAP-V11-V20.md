# Programme des campagnes V11–V20

Ordonné par réduction du risque : qualifier ce qui existe avant d'ajouter.

| Campagne | Objectif | Critère de sortie (preuve) |
|---|---|---|
| **V11** Qualification VPS | audit, Ultra-Lite déployé en 127.0.0.1, `qwen3:0.6b` mesuré ; `qwen3:1.7b` si RAM ≥ 4 Gio | `audit-*.txt`, `state/qualification-*.json` PASS, p50/p95, RAM des autres apps inchangée |
| **V12** Enterprise isolé | PostgreSQL + Valkey + worker sur un gabarit identique au VPS ; restauration PG chronométrée ; charge progressive | rapport de restauration (RPO/RTO), courbe de charge, seuils de 429 |
| **V13** Documents asynchrones | stockage chiffré des fichiers par tenant, OCR asynchrone via la file, évaluation PaddleOCR (licence + RAM) | 50 vrais documents DSIG : taux de mots corrects, durée |
| **V14** RAG qualifié | BGE-M3 vs alternative légère (RAM, latence, rappel@5) sur corpus annoté ; seuil `min_score` calibré | jeu d'évaluation versionné, métriques ≥ seuils convenus |
| **V15** Clés et quotas en base | `auth_lookup` en production, rotation des clés, quotas persistants, compteur d'usage | tests RLS + facturation à l'usage rapprochée |
| **V16** Observabilité | métriques (latence, file, 429, RAM), alertes, journaux centralisés, SLO | tableau de bord, alerte testée |
| **V17** Pilotes clients | Guinea Tender IA (RAG) puis Kora Finance (extraction) avec données réelles consenties | retour utilisateur signé, incidents = 0 fuite |
| **V18** ML réel | données client, validation métier, fiches modèle, dérive surveillée | modèle `qualified_for_business = true` validé par le métier |
| **V19** Voix | STT faster-whisper `base`/`small` qualifié sur gabarit VPS ; TTS si licence de voix validée | mesures RAM/latence, licence archivée |
| **V20** Audit et GO commercial | test d'intrusion externe, conformité protection des données, dossier commercial, plan de reprise | rapport d'audit sans critique ouverte, décision GO signée |

Prérequis transverses : validation juridique des licences de modèles exacts ;
décision sur l'hébergement des données de santé et de mineurs ; capacité
serveur (la vision locale et les modèles > 2B exigent un serveur dédié ou GPU).
