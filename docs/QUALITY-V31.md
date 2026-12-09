# V31 — Business Quality Engine

Couche mutualisée de validation métier (`app/gateway/quality/`). Elle s'intercale entre l'extraction
(V23 `/v1/documents/analyze`, OCR, connecteurs SaaS, modèle) et toute action métier (suggestion
d'écriture Kora, matrice de conformité Guinea Tender). Elle dit ce qui est **certain**, ce qui
**manque**, ce qui est **ambigu**, et **pourquoi** ; elle ne décide jamais à la place d'une personne.

> État : bibliothèque interne, testée (unitaires et PostgreSQL réel). **Pas encore exposée par l'API**,
> pas encore branchée dans Kora Finance ni dans Guinea Tender IA (V35, V36). Aucun effet en production.

## Chaîne

```
candidats (rule | ocr | llm | human, confiance, page, extrait source)
   → lecture déterministe (values.py : Decimal, dates, devises)
   → politique de l'application (policies.json)
   → rapport : valeurs certaines, anomalies expliquées, contrôles passés / non applicables
   → décision humaine (decisions.py) → historique durable (audit_log, append-only, RLS)
```

## Décisions du rapport

| Décision | Sens | Approbation |
|---|---|---|
| `blocked` | au moins un risque métier (valeur manquante, ambiguë, contradictoire, estimée par un modèle, total faux…) | **impossible** ; seul un rejet motivé est accepté |
| `review` | points à relire (confiance faible, date hors période, motif amont) | possible si **chaque** code est explicitement pris en compte (`acknowledged`) |
| `ready` | rien à signaler | validation humaine **toujours** requise (`human_validation` ne peut pas être désactivé) |

## Lecture des valeurs (déterministe)

- **Montants** : `Decimal` uniquement. Écritures françaises (`1 500 000,00`), anglaises (`1,500,000.00`),
  normalisées (`1475000`) et devises en tête ou en fin (`GNF`, `FG`, `FCFA`, `€`, `EUR`, `USD`).
  - `1,500` ou `1.500` en EUR/USD ou sans devise : **`ambiguous_amount`** (1,5 ou 1 500 ?), bloquant.
  - En GNF/XOF (sans décimales), `1,500` vaut 1 500 ; `1 500,00` est accepté (centimes nuls) ;
    `1 500,50` est refusé.
  - Montant négatif ou entre parenthèses (avoir) : **`negative_amount`**, bloquant (non pris en charge).
  - Devise du montant différente de celle du document : `conflicting_currency`.
  - Groupement irrégulier (`15 00`) : `invalid_amount`.
- **Dates** : ISO, `JJ/MM/AAAA` (convention guinéenne), `1er mars 2026`, mois abrégés. Année sur deux
  chiffres : **`ambiguous_date`** ; date inexistante (31/02) : `invalid_date`.
- **Plusieurs lectures** d'un même champ : identiques (après normalisation) → acceptées ; différentes →
  `conflicting_values`, bloquant, avec toutes les sources.
- **Valeur proposée par un modèle** (`origin="llm"`) : jamais certaine. Montant, date, devise ou champ
  exigé → `llm_estimate` bloquant ; texte facultatif → relecture.
- **Correction humaine** (`origin="human"`) : remplace les lectures automatiques du champ.

## Politiques livrées (`app/gateway/quality/policies.json`)

| Politique | Application | Champs exigés | Contrôles |
|---|---|---|---|
| `kora-finance.invoice` | Kora Finance | numéro, date, devise, HT, TVA, TTC (montants : confiance ≥ 90) | TTC = HT + TVA (exact, bloquant) ; HT > 0 ; date ≤ échéance ; date dans les 730 derniers jours et pas dans le futur (relecture) |
| `guinea-tender.dao` | Guinea Tender IA | numéro, date limite de dépôt (confiance ≥ 90) | date du document ≤ date limite (bloquant) ; date limite pas déjà passée (relecture) |
| `generic.document` | toutes | aucun | lecture des valeurs seulement |

Une politique est validée au chargement : champ déclaré deux fois, montant sans champ devise, contrôle
sur un champ absent ou d'un autre type, devise non prise en charge, type de contrôle inconnu → refus.
Elle ne contient aucun code exécutable.

## Validation humaine et historique

`decide()` refuse, sans rien écrire :

| Code | Cas |
|---|---|
| `self_validation` | le demandeur valide sa propre soumission |
| `missing_role` | le validateur n'a pas le rôle `quality-approver` |
| `blocked` | approbation d'un rapport bloquant |
| `unacknowledged` | approbation sans prise en compte de chaque point de relecture |
| `missing_reason` | rejet sans motif |
| `missing_actor` | demandeur ou validateur vide |

`PostgresQualityHistory.record()` écrit `quality.decision` dans `audit_log` (ajout seul, RLS, rôle
`dsig_app`) :
- **une seule décision par rapport et par tenant** : le rejeu identique est idempotent, une décision
  contraire lève `QualityConflict` ; les écritures concurrentes sont sérialisées par un verrou
  consultatif de transaction (`pg_advisory_xact_lock`), sans migration ;
- la décision n'existe que si l'écriture a réussi (`AuditUnavailable` sinon) ;
- le détail ne contient **aucune valeur du document** : condensat du rapport (`digest`), politique,
  codes d'anomalie, décision, acteurs, motif nettoyé des secrets.

Le `digest` couvre la politique, la date d'évaluation et tous les candidats : une valeur modifiée donne
un nouveau rapport, donc une nouvelle décision.

## Preuves (2026-12-09, poste local Windows, Python 3.12)

| Suite | Environnement | Résultat |
|---|---|---|
| `tests/unit/test_quality_engine.py` | local | 80 passés, 0 ignoré |
| `tests/unit` complet | local | 281 passés, 3 ignorés (préexistants, hors V31) |
| `tests/integration/test_v31_quality.py` | PostgreSQL réel `pgvector/pgvector:1.0.0-pg17`, rôle `dsig_app` | 5 passés, 0 ignoré : durabilité, RLS, rejeu, décision contraire refusée, 6 passerelles concurrentes → 1 ligne, `UPDATE` refusé même au propriétaire, base indisponible |
| V03 + V27 + V31 intégration ensemble | idem + Valkey réel | 38 passés, 0 ignoré |
| ruff, bandit (`-c pyproject.toml -r app ml`) | local | OK |

GitHub Actions n'a pas pu s'exécuter (facturation du compte bloquée le 2026-12-09) : **aucune preuve CI**
pour l'instant. Rien n'a été exécuté sur le VPS.

## Limites et suite

- Pas d'API : l'exposition (`POST /v1/quality/evaluate`, scope dédié, OpenAPI, SDK) est une étape
  séparée, après relecture de cette bibliothèque.
- Pièces exigées d'un DAO (listes, puces multilignes) : pas encore un type de champ ; à ajouter avec V35.
- Avoirs : refusés explicitement, pas traités.
- Pas de tolérance d'arrondi sur TTC = HT + TVA : un écart d'une unité bloque (choix délibéré).
