# Qualification indépendante et industrialisation OVH (session Claude 2)

Branche `feature/ovh-independent-qualification`, travaillée dans un worktree
isolé. Elle **n'ajoute que** `scripts/qualification/`, `tests/qualification/`
et `docs/qualification/` : **aucun fichier existant n'est modifié**, donc aucun
conflit avec la campagne V11–V20 de la session 1. Budget API d'IA externe : 0 €
(Ollama local uniquement ; un test interdit tout appel à une API d'IA payante).

## Documents

| Chantier | Document | État |
|---|---|---|
| Q01 audit | [AUDIT-Q01.md](AUDIT-Q01.md) | **fait** (GitHub + VPS en lecture seule) |
| Q01/Q08 sécurité | [SECURITE.md](SECURITE.md) | **fait** (constats S1–S8) |
| Q02 modèles, Q03 protection | [BENCHMARK.md](BENCHMARK.md) | **mesuré sur le VPS le 2026-12-12** : bge-m3 réussi, qwen3:0.6b et 1.7b sous les seuils |
| Q04 migration | [MIGRATION.md](MIGRATION.md) | `plan` exécuté sur le VPS ; `apply`/`rollback` **non exécutés** (autorisation requise) |
| Q05 sauvegarde | [RESTAURATION.md](RESTAURATION.md) | aller-retour chiffré testé en CI ; **pas encore lancé sur le VPS** (clé publique et bucket B2 requis) |
| Q06 non-régression | [NON-REGRESSION.md](NON-REGRESSION.md) | **référence mesurée** (7 applications, 30 conteneurs) ; 4 essais pendant l'IA, 2 PASS et 2 FAIL (latence) |
| Q07 métier | [METIER.md](METIER.md) | 8 jeux synthétiques, évaluateurs ; références statistiques mesurées |
| Q08 résultats, maturité, GO/NO-GO | [RESULTATS.md](RESULTATS.md) | généré à partir des preuves : **NO-GO, 55/100** sur la grille initiale à 12 objectifs (score officiel : `docs/MATURITY.md`) |
| Preuves brutes | [evidence/](evidence/) | audit, référence du garde-fou, référence des applications |

## Ce que vous devez exécuter (dans l'ordre)

Toutes les commandes se lancent sur le VPS depuis `/home/ubuntu/dsig-ai-gateway-q2/wt`.

```bash
# 0. État du VPS (lecture seule)
bash scripts/qualification/q03-guard.sh check

# 1. Q02 + Q06 : banc qwen3:0.6b + bge-m3 sous garde-fou, avec non-régression
#    (démarre le SEUL conteneur ollama existant, configuration V0.1 : 1 CPU, 1 792 Mio)
START_AI=oui bash scripts/qualification/q02-models.sh

# 2. Q07 : qualification métier (LLM + RAG)
bash scripts/qualification/q07-business.sh

# 3. Q05 : sauvegarde chiffrée puis restauration isolée
export BACKUP_GPG_RECIPIENT=<empreinte de la clé publique DSIG>  B2_BUCKET=<bucket dédié>
bash scripts/qualification/q05-backup.sh
bash scripts/qualification/q05-restore-test.sh <archive .tar.gpg>   # là où se trouve la clé privée

# 4. Q04 : migration vers la version du dépôt (après lecture du plan)
OLLAMA_MEM_LIMIT=2g bash scripts/qualification/q04-migrate.sh plan
OLLAMA_MEM_LIMIT=2g CONFIRM=oui bash scripts/qualification/q04-migrate.sh apply
#    puis relancer l'étape 1 sur la nouvelle configuration (2 CPU)

# 5. Q08 : régénérer les résultats, maturité et GO/NO-GO
bash scripts/qualification/q08-report.sh state/qualification docs/qualification/evidence
```

Pour archiver une campagne, copiez dans `docs/qualification/evidence/` les
fichiers `state/qualification/run-<ts>/` utiles. Ils contiennent des réponses
de modèle sur des données synthétiques et aucun secret.

## Projection de maturité

Ce qui suit est une **projection, pas un résultat**. Si toutes les étapes
ci-dessus passent leurs critères, `report.py` donnerait :

| Objectif | Aujourd'hui | Si tout passe |
|---|---|---|
| Inférence Qwen3 0.6B | 10 | 85 |
| Socle Ultra-Lite (migration vérifiée) | 70 | 85 |
| Exploitation (restauration + migration) | 35 | 85 |
| V06 RAG (rappel@3 ≥ 0,8 avec bge-m3) | 55 | 70 |
| V05 OCR (CER ≤ 5 %, Enterprise) | 60 | 70, mais **Enterprise NO-GO sur ce VPS** |
| V07/V10 ML (dsig_ml ≥ référence naïve) | 50 | 60 |
| **Global** | **51** | **≈ 65** |

**L'objectif intermédiaire de 85/100 n'est pas atteignable sur ce seul VPS par
des tests.** Il faut en plus :

- un hôte ou gabarit doté d'au moins 4 Gio de mémoire disponible
  supplémentaire pour qualifier le profil Enterprise (V03, V04, V05) ;
- une application DSIG réellement connectée (Intégrations, 30) ;
- un test d'intrusion externe (Sécurité, 70) ;
- un corpus réel annoté.

99/100 exige de surcroît production supervisée, client réel et audit externe
(échelle de `docs/MATURITY.md`).

## Coordination avec la session 1

1. **Réserve du garde-fou V11-A** : `scripts/membudget.py` utilise
   `max(1 Gio, 10 % RAM)` ≈ 1,14 Gio, alors que le cahier des charges impose
   **3 Gio**. À corriger par la session 1 ou à forcer avec
   `DSIG_RESERVE_MIN_MIB=3072`.
2. **Un seul garde-fou permanent** : le timer `dsig-ai-watchdog` (V11-A) **ou**
   `q03-guard.sh systemd-units`, jamais les deux.
3. **`OLLAMA_MEM_LIMIT=3g`** par défaut dans `compose.yaml` (propriété de la
   fondation) ne garantit pas la réserve sur ce VPS ; `2g` la garantit.
4. **`docs/OWNERSHIP.md`** affirme que `main` est protégée : c'est faux
   (aucune protection disponible sur ce plan GitHub, SECURITE.md S1).
5. **Ordre de fusion** : la PR #14 avant `feature/v11-model-router` et
   `feature/v12-quotas-billing`, qui l'empilent.
6. **Aucun banc simultané** : les deux sessions mesurent le même Ollama
   (`NUM_PARALLEL=1`). Des mesures concurrentes se fausseraient mutuellement.
   Prévenir avant de lancer `q02-models.sh` ou `24-ovh-qualification.sh`.
7. Cette PR vise `main`, sans fusion automatique. Elle peut aussi être rebasée
   sur `integration/v11-v20` si la DSIG préfère ce chemin.
