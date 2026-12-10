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
| `review` | points à relire (confiance faible, saisie humaine, valeur du modèle confirmée, écart de période, motif amont) | possible si **chaque point** est explicitement pris en compte : `acknowledged` contient l'identifiant de chaque point (`low_confidence:montant_ht`, `upstream_review:document#2`…), jamais un code global |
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
  chiffres : **`ambiguous_date`** ; date inexistante (31/02) : `invalid_date`. Pour une devise dont les
  documents suivent souvent `MM/JJ` (USD), une date numérique dont jour et mois sont tous deux ≤ 12 et
  différents est **`ambiguous_date`** (bloquant) ; l'ISO lève l'ambiguïté.
- **Appel direct de `parse_amount` sans devise** : `12,5` ou `1,234.567` sont lus (séparateurs non
  ambigus) ; dans le moteur, des montants sans devise établie bloquent toujours (`amount_without_currency`).
- **Plusieurs lectures** d'un même champ : identiques (après normalisation) → acceptées ; différentes →
  `conflicting_values`, bloquant, avec toutes les sources.
- **Valeur proposée par un modèle** (`origin="llm"`) : jamais certaine. Seule source d'un montant, d'une
  date, d'une devise ou d'un champ exigé → `llm_estimate` **bloquant** ; confirmée par une lecture
  déterministe identique, ou texte facultatif → `llm_estimate` à relire.
- **Confiance** : sous `min_confidence` → relecture (`low_confidence`) ; sous 50 pour un montant, une
  date ou une devise → **bloquant** (`very_low_confidence`), seule une saisie humaine peut la remplacer.
- **Saisie humaine** (`origin="human"`) : remplace les lectures automatiques du champ, **et** ajoute un
  point `human_correction` à relire (sources : lectures remplacées + saisie). Le rapport et la décision
  portent `corrected_fields` (noms seulement). Une API ne doit jamais accepter `origin="human"` du client :
  la saisie doit être attribuée à l'identité authentifiée.
- **Aucune valeur** : `no_values`, bloquant. Texte ou identifiant de plus de 200 caractères : `invalid_value`.

## Politiques livrées (`app/gateway/quality/policies.json`)

| Politique | Application | Champs exigés | Contrôles |
|---|---|---|---|
| `kora-finance.invoice` | Kora Finance | numéro, date, devise, HT, TVA, TTC (montants : confiance ≥ 90) | TTC = HT + TVA (exact, bloquant) ; HT > 0 ; date ≤ échéance ; date dans les 730 derniers jours et pas dans le futur (relecture) |
| `guinea-tender.dao` | Guinea Tender IA | numéro, date limite de dépôt (confiance ≥ 90) | date du document ≤ date limite (bloquant) ; date limite déjà passée → **bloquant** |
| `generic.document` | toutes | aucun | lecture des valeurs seulement |

Une politique est validée au chargement : champ déclaré deux fois, montant sans champ devise, contrôle
sur un champ absent ou d'un autre type, devise non prise en charge, type de contrôle inconnu → refus.
Elle ne contient aucun code exécutable.

## Validation humaine et historique

`decide()` refuse, sans rien écrire :

| Code | Cas |
|---|---|
| `self_validation` | le demandeur valide sa propre soumission (comparaison insensible à la casse ; les identités doivent venir de l'authentification) |
| `missing_role` | le validateur n'a pas le rôle `quality-approver` |
| `blocked` | approbation d'un rapport bloquant |
| `unacknowledged` | approbation sans prise en compte de chaque point de relecture (par identifiant de point) |
| `missing_reason` | rejet sans motif |
| `missing_actor` | demandeur ou validateur vide |

Chaque évaluation porte un **sujet** (`subject`) : ce qui est jugé (empreinte du document, ou dossier
et version). `PostgresQualityHistory.record()` écrit `quality.decision` dans `audit_log` (ajout seul,
RLS, rôle `dsig_app`), avec `target` = sujet :
- **une seule décision par sujet et par tenant** : le rejeu identique est idempotent, une décision
  contraire lève `QualityConflict`. Un rejet ne se contourne donc pas en réévaluant le même document un
  autre jour (nouveau `digest`, même sujet) ; une correction doit produire un nouveau sujet (version) ;
- écritures concurrentes sérialisées par un verrou consultatif de transaction (`pg_advisory_xact_lock`,
  clé incluant le tenant). **Condition : isolation READ COMMITTED** (défaut PostgreSQL) — la lecture qui
  suit le verrou voit alors la décision de l'autre transaction ; `record` vérifie l'isolation et refuse
  d'écrire sinon (en REPEATABLE READ l'instantané précéderait le verrou). L'index unique de la
  migration V31-B (0008) ferme la question au niveau de la base ;
- la décision n'existe que si l'écriture a réussi (`AuditUnavailable` sinon) ; pas de cache des
  tenants (un tenant désactivé cesse aussitôt d'écrire) ;
- le détail contient : sujet, condensat, politique, décision du rapport, codes d'anomalie, identifiants
  des points pris en compte, **noms** des champs saisis à la main, acteurs, motif. Il ne contient pas
  les valeurs extraites. Le **motif est libre** : il est nettoyé des secrets et ses suites de chiffres
  (montants, NIF, téléphones) sont masquées (`[nombre]`), mais un nom saisi par le validateur y resterait —
  consigne : motiver sans données personnelles.

Le condensat `quality-report-v2` lie le contenu de la politique, les candidats et
les motifs amont au rapport rendu au valideur. Le rapport lie notamment le sujet,
la date, les valeurs, les contrôles et les extraits visibles. Un extrait est
borné aux 160 premiers caractères. Les candidats sont évalués dans le même
ordre canonique que celui utilisé pour le condensat. L’ordre d’arrivée
des candidats laisse ainsi le rapport et le condensat identiques.
Les décisions déjà enregistrées conservent leur condensat. Pour une nouvelle
évaluation d'un sujet qui a déjà reçu une décision, ouvrir une nouvelle version
explicitement tracée par le service appelant.

## Preuves (2026-12-09, poste local Windows, Python 3.12)

| Suite | Environnement | Résultat |
|---|---|---|
| `tests/unit/test_quality_engine.py` | local | 101 passés, 0 ignoré (dont empreinte stable sous 4 `PYTHONHASHSEED`) |
| `tests/unit` complet | local | 302 passés, 3 ignorés (préexistants, hors V31) |
| `tests/integration/test_v31_quality.py` | PostgreSQL réel `pgvector/pgvector:1.0.0-pg17`, rôle `dsig_app` | 8 passés, 0 ignoré : durabilité, RLS, rejeu, décision contraire refusée, rejet non contournable le lendemain, 6 passerelles concurrentes → 1 ligne, isolation REPEATABLE READ refusée, `UPDATE` refusé même au propriétaire, base indisponible |
| V03 (21) + V27 gouvernance (12) + V31 (8) ensemble | idem + Valkey réel | 41 passés, 0 ignoré |
| ruff, bandit (`-c pyproject.toml -r app ml`) | local | OK |

GitHub Actions n'a pas pu s'exécuter (facturation du compte bloquée le 2026-12-09) : **aucune preuve CI**
pour l'instant. Rien n'a été exécuté sur le VPS.

## Limites et suite

- Pas d'API : l'exposition (`POST /v1/quality/evaluate`, scope dédié, OpenAPI, SDK) est une étape
  séparée, après relecture de cette bibliothèque.
- Pièces exigées d'un DAO (listes, puces multilignes) : pas encore un type de champ ; à ajouter avec V35.
- Avoirs : refusés explicitement, pas traités.
- Pas de tolérance d'arrondi sur TTC = HT + TVA : un écart d'une unité bloque (choix délibéré).
