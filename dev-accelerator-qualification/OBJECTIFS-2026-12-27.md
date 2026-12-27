# Vérifier les objectifs de consommation et de maturité

## Résultat au 27 décembre 2026

**Gain supérieur à 50 % sur tâches complètes non établi.** Dans les archives, le seul essai qui dépasse
50 % est un appel minimal par modèle demandant de répondre OK. Les compteurs incluent les lectures et
écritures du cache. Les valeurs sont des tokens d'entrée et ne mesurent ni le prix payé ni les sorties.

| Modèle | Configuration initiale | Configuration allégée | Baisse |
|---|---:|---:|---:|
| Haiku | 42 194 | 14 226 | 66,28 % |
| Sonnet | 41 625 | 13 657 | 67,19 % |
| Opus | 41 524 | 13 556 | 67,35 % |

La [revue du 26 décembre](REVUE-2026-12-26.md) porte sur 128 essais de développement. Aucun ne teste
la combinaison des deux options du profil essentiel. La comparaison historique la plus proche mesurait
37,8 à 37,9 % en retirant les MCP configurés. Les gains ne s'additionnent pas.

### Relecture locale sans consommation fournisseur

Depuis la racine du dépôt sous Bash, avec Python 3.12.

```bash
q=dev-accelerator-qualification
python3 -B "$q/bench/cout_fixe.py" "$q/results/cout-fixe.jsonl"
python3 -B -m unittest discover -s "$q/bench" -v
python3 -B "$q/bench/analyse.py" --exceed-50 "$q"/results/bench*.json
```

La dernière commande rend 2 sur les archives tant que les paires requises manquent.
Les appels minimaux servent à identifier des pistes, jamais à valider le gain sur tâches complètes.

## Essai facultatif sur une session Claude Code

Réserver ce profil aux tâches autonomes qui ne nécessitent ni skills ni connecteurs. Ne pas l'utiliser
lorsqu'un outil ou une consigne obligatoire en dépend. Vérifier les [options du client](https://code.claude.com/docs/en/cli-reference).
Le profil limite les MCP configurés et désactive les commandes et skills pour la session. Des outils intégrés
peuvent rester disponibles. Il ne modifie aucun fichier de configuration.

```bash
claude --strict-mcp-config --disable-slash-commands
```

Quitter cette session et relancer normalement pour retrouver la configuration habituelle.
L'effet mesuré concerne cette configuration de client. Il ne saurait être attribué au moteur du module.

## Banc sur les tâches de développement

Ce banc lance 24 appels au minimum pour le plan ci-dessous. Il consomme du quota et peut entraîner une
facturation selon le compte. Ne l'exécuter que dans un environnement autorisé, sans surcoût accepté par défaut,
avec les sources et le journal expurgé approuvés pour le fournisseur. Les prérequis DSIG_BENCH_VENV et
DSIG_BENCH_CI_LOG sont décrits dans [README.md](README.md). Le journal doit correspondre au cas CI d'origine.
Utiliser une copie de travail de confiance, une sortie nouvelle et un client authentifié compatible.

```bash
q=dev-accelerator-qualification
revision=$(git rev-parse HEAD)
python3 -B "$q/bench/run.py" --model sonnet --baseline "$revision" --candidate "$revision" \
  --arms actuel essentiel --reps 3 --out "$HOME/dsig-essentiel-sonnet.json"
python3 -B "$q/bench/analyse.py" --exceed-50 "$HOME/dsig-essentiel-sonnet.json"
```

Les deux bras utilisent le même commit de référence, sans installation d'adaptateurs. Les essais alternent
l'ordre des bras. Les quatre tâches sont la correction d'un défaut, la localisation d'une méthode,
le diagnostic CI et l'ajout d'une option. Critères retenus pour ce nouveau seuil, plus exigeants que
le seuil historique de 30 %.

- Au moins trois répétitions des quatre tâches et aucune paire manquante. Les compteurs d'entrée, de sortie
  et de cache sont requis. Une révision de référence explicite est indispensable.
- Toutes les tâches réussissent les vérifications fonctionnelles dans les deux bras et les appels
  se terminent normalement.
- La médiane des réductions appariées et la borne basse de l'intervalle bootstrap à 95 % dépassent
  strictement 50 %. L'intervalle réutilise le calcul historique sur les paires. Quatre familles de tâches
  ne suffisent pas pour généraliser aux autres dépôts.

Le mode `--exceed-50` rend 0 si l'objectif est atteint pour chaque fichier, 1 si un essai complet le refuse
et 2 pour une preuve manquante ou invalide. Le mode historique `--require-gain` reste distinct.

## Maturité et décision

Le dernier score documenté est de **55/100** (825 points sur 15 chantiers). Dépasser 90 demanderait plus
de 1 350 points. Selon [la grille du dépôt](../docs/MATURITY.md), même 15 chantiers tous qualifiés sur cible
au niveau 85 totaliseraient 1 275 points. Le niveau suivant exige une exploitation en production supervisée
et des restaurations vérifiées. Aucune production n'est autorisée dans cette campagne.

Les priorités vérifiables restent un essai du [poste Windows 11 et de Cursor](WINDOWS-CURSOR.md),
des mesures sur les tâches complètes et un corpus CI indépendant. Le niveau des chantiers reste inchangé
tant que les preuves correspondantes ne sont pas réunies.
