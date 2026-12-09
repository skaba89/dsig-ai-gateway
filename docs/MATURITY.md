# Matrice de maturité (2026-12-09, campagne V11–V20)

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
| Socle Ultra-Lite (auth, limites, readiness, scripts) | 70 | **70** | CI + répétition OVH sur runner (installation réelle) | qualification sur le VPS (85) |
| Inférence locale (Qwen3) | 10 | **55** | Ollama 0.40.21 réel sur runner : 0.6B 8–10/16, **1.7B 14/16**, pic 1 830 Mio sous limite 2 Gio, 0 OOM (runs 48189333927, 48191091618) ; verdict fonctionnel PARTIAL | mesure sur le VPS + RAG pour les questions de connaissance |
| V03 PostgreSQL, RLS, migrations | 70 | **70** | 63 tests d'intégration réels ; chaîne 0001→0004 testée (une tête) | restauration sur gabarit cible |
| V04 File, worker, cache | 70 | **70** | inchangé | coupure Valkey en isolé |
| V05 Documents / OCR | 60 | **60** | inchangé | corpus réel DSIG |
| V06 RAG | 55 | **55** | inchangé ; modèle et embeddings simulés | BGE-M3 mesuré, rappel@k annoté |
| V07/V10 ML | 50 | **50** | données synthétiques uniquement | données client + validation métier |
| V08/V09 Voix, vision | 25 | **25** | contrats seulement | mesures isolées |
| Sécurité / DevSecOps | 70 | **70** | + rotation de clés à expiration, rôles, rétention, SBOM, chaîne de signature cosign vérifiée | test d'intrusion externe |
| Intégrations DSIG | 30 | **45** | adaptateurs V16 testés contre la passerelle réelle (Kora idempotent, drapeaux, mode dégradé) ; **aucune application connectée** | pilote Kora ou Guinea Tender en REC |
| Exploitation (sauvegarde, restauration, retour arrière) | 35 | **70** | sauvegarde chiffrée age + empreinte, archive altérée refusée, restauration isolée **RTO 1,7 s** (runner, 1 000 docs synthétiques) | restauration chronométrée sur le VPS |
| Licences commerciales | 65 | **65** | inchangé ; licences npm non contrôlées en CI | validation juridique |
| V11 Routeur de modèles | — | **70** | 14 tests + routage réel avec Ollama dans la répétition | qualification VPS |
| V12 Quotas et facturation | — | **70** | réservation atomique Lua contre Valkey réel : 40 appels concurrents, limite 7 → exactement 7 ; remboursements | charge réelle en REC |
| V14 Cockpit | — | **50** | Playwright navigateur → BFF → passerelle réelle (Ollama simulé) ; 8 écrans sur données réelles, **5 indisponibles** (pas d'API d'administration) | API d'administration + déploiement |
| V15 SDK Python / TypeScript | — | **70** | contrat contre l'application réelle ; TS bout en bout ; types générés et vérifiés | publication + adoption par une application |
| V17 Observabilité | — | **50** | règles et configuration validées (promtool, amtool), tests unitaires d'alertes ; jamais exécutée contre la passerelle en marche | Prometheus réel sur le VPS, envoi Telegram vérifié |
| V19 Livraison (GHCR, signature, porte) | — | **50** | images, Trivy, SBOM, signature/vérification réelles (registre jetable) ; porte testée ; **aucune publication réelle** | clé DSIG + première version publiée + REC |

## Score global : **59 / 100** (1 065 / 18)

Sur les 12 objectifs de la campagne précédente seuls : 705 / 12 ≈ **59** (contre 51).

## Pourquoi ni 85 ni 99

- **85** exige une qualification sur le VPS OVH. Aucun accès au VPS n'a été utilisé
  par cette campagne : l'étape d'installation (`CONFIRM_OVH=yes`) reste à exécuter
  par l'exploitant, et le budget mémoire n'y est GO qu'avec `OLLAMA_MEM_LIMIT=2g`
  et ≥ 5 760 Mio disponibles (5,6 à 5,9 Gio mesurés au repos par l'audit Q01).
- **99** exige production supervisée, client réel et audit externe : aucun test ne le remplace.
