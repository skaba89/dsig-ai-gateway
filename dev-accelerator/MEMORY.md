# Mémoire du projet

Décisions encore valables, une par section, la plus récente en bas. Ajouter avec `memory.py add`, contrôler avec
`memory.py check`. Une décision dépassée passe au statut `remplacé` et garde ses preuves.
Le détail de la campagne initiale est dans [le journal du 13 décembre 2026](JOURNAL-2026-12-13.md).

## 2026-12-13 — Le module ne touche ni au routeur ni aux quotas de la Gateway

- Statut : actif
- Preuves : `docs/OWNERSHIP.md`, `dev-accelerator/owners.json`
- Pourquoi : outil de développement local, sans service permanent.

## 2026-12-13 — Couper les MCP inutiles économise des tokens, pas le module

- Statut : actif
- Preuves : #98, `dev-accelerator-qualification/RAPPORT.md`
- Pourquoi : 38 % de tokens en moins sans MCP sur 64 essais ; aucun gain démontré pour le module.

## 2026-12-13 — Classer les échecs CI par règles, pas par Ollama

- Statut : actif
- Preuves : #98, `dev-accelerator-qualification/results/ci-ollama.json`
- Pourquoi : 21 cas de contrôle justes sur 24 contre 12 pour le meilleur modèle local essayé.

## 2026-12-13 — Module corrigé accepté comme outil facultatif, sous conditions

- Statut : actif
- Preuves : #99, `d2c37a5`, #101
- Pourquoi : restent ouverts la relecture par un tiers et l'essai sur Windows 11 et dans Cursor.
