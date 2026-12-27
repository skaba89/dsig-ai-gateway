# Qualification indépendante de DSIG AI Dev Accelerator

Ce dossier juge le module `dev-accelerator/` sans le modifier. L'auteur du module et le relecteur sont
deux agents distincts. Rien ici n'est installé, déployé ou exécuté en permanence.

| Fichier | Rôle |
|---|---|
| `CANDIDATE.json` | SHA exacts jugés. Les changer impose de rejouer toutes les preuves |
| `checkout_candidate.py` | assemble ces SHA dans un clone jetable |
| `bench/run.py` | avant/après sur quatre tâches réelles, oracles automatiques, compteurs du fournisseur |
| `ci_eval.py`, `corpus/` | classement de 64 échecs GitHub Actions réels de ce dépôt |
| `bench/analyse.py`, `bench/fixed_cost.sh` | résumé statistique, contexte fixe d'une session |
| `windows_cycle.ps1` | cycle réel de l'installeur sous Windows PowerShell 5.1 |
| `results/` | sorties brutes |
| `RAPPORT.md` | constats, décision, score de maturité |

Propriété : `dev-accelerator-qualification/**` et `.github/workflows/dev-accelerator-qualification.yml`.
Ce workflow est un fichier nouveau. Il relève de la sécurité dans `docs/OWNERSHIP.md` et demande donc sa relecture.

## Rejouer

```bash
python3 dev-accelerator-qualification/checkout_candidate.py origine /tmp/candidat
python3 dev-accelerator-qualification/ci_eval.py --engine /tmp/candidat/dev-accelerator/engine.py

# Consomme le quota de l'abonnement Claude. Prérequis : claude connecté, rg, venv de app/requirements-dev.txt
export DSIG_BENCH_VENV=/chemin/venv DSIG_BENCH_CI_LOG=/chemin/job-150274119833.log
python3 dev-accelerator-qualification/bench/run.py --candidate <sha> --reps 3 --model haiku --out resultat.json
```

Le journal `150274119833` s'obtient par `gh api repos/skaba89/dsig-ai-gateway/actions/jobs/150274119833/logs`
tant que GitHub le conserve. Lancer le banc hors du dossier temporaire d'une session Claude Code : `CLAUDE.md`
n'y est pas chargé, ce qui fausserait la mesure.

## DEV15 — Vérifier les mesures hors ligne

Depuis la racine du dépôt, ces commandes relisent les archives sans lancer de modèle.

```bash
python3 -B -m unittest discover -s dev-accelerator-qualification/bench -v
python3 -B dev-accelerator-qualification/bench/analyse.py dev-accelerator-qualification/results/bench*.json
```

Une réduction positive indique une économie. Chaque paire correspond à une même tâche et une même répétition.
Pour conclure à un gain de tokens, il faut une baisse médiane d'au moins 30 %, une borne basse de l'intervalle
bootstrap à 95 % strictement positive et aucune réussite perdue. L'analyse exige aussi au moins deux paires
et une réussite de référence. Une tâche passée de succès à échec reste une régression même si une autre progresse.

Le mode rapport rend 0 pour une comparaison complète, y compris si le gain est refusé. Ajouter `--require-gain`
pour rendre 1 dès qu'une comparaison échoue au critère. Un fichier invalide, des paires manquantes ou des tokens
indisponibles rendent 2. Les données de durée ou de prix indisponibles restent ND. Les prix sont indicatifs.
Ces sorties jugent le gain sur chaque comparaison, sans autoriser une mise en production.

Les prochains essais enregistrent les révisions résolues et le plan demandé. Pour les anciennes archives sans plan,
le contrôle porte sur les tâches, bras et répétitions observés. Il ne peut détecter une dernière répétition
entièrement absente. Les résultats d'origine et les révisions figées restent inchangés.

Voir la [réévaluation du 26 décembre](REVUE-2026-12-26.md).

## Objectifs du 27 décembre 2026

Le [protocole de vérification](OBJECTIFS-2026-12-27.md) distingue les tokens du démarrage, les mesures
appariées sur quatre tâches et la maturité. Le profil Claude Code `essentiel` est facultatif. Aucune
exécution supplémentaire n'est ajoutée au banc par défaut.

### DEV11 — Rejeu du 20 décembre 2026

Sur 149 commits hors fusion des références locales entre le 19 décembre à 20 h UTC
et le 22 à 0 h UTC, 106 ont renvoyé 292 runs Actions (224 réussites, 62 annulations,
6 échecs). Après le réglage 6a6943b, retenir les six échecs de ci et associer à chacun,
par identifiant croissant, le prochain run ci réussi disponible sans réemploi.
Pour le job « lint + sast + unit », les étapes GitHub déterminent avant rejeu les
attendus (4 Ruff, 2 tests unitaires, 6 succès). Aucun job commun avec les 64 précédents.

Voir corpus/ci_20261220.json et results/ci_20261220.json. Les 12 classifications
concordent. Échantillon apparié sur une journée et un seul job, sans validation
externe ni estimation du taux réel en production. Aucun gain de tokens mesuré.

Depuis ce dossier, récupérer chaque journal dans un dossier privé via
`gh api repos/skaba89/dsig-ai-gateway/actions/jobs/<job>/logs` en lecture
Actions (préserver les octets UTF-8). Lancer `python ci_holdout.py --logs DOSSIER_PRIVE` avec les fichiers
`<job>.log` hors dépôt. Le SHA-256 porte sur UTF-8 sans BOM, CRLF convertis en LF,
sans LF finaux. Sortie 0 si concordance, 1 si divergence, 2 sans score pour une
collecte incomplète (expiration possible chez GitHub). Ne jamais versionner les logs.
Tests locaux via `python -m unittest test_ci_holdout`.
