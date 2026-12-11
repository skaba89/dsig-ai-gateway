# Dossiers de qualité métier

L’API évalue les candidats fournis par un producteur applicatif de confiance avec
les politiques V31. Elle enregistre dans PostgreSQL une version soumise à une
décision humaine. L’application continue à conserver le dossier et ses pièces
dans son propre stockage. Les routes sont désactivées par défaut.

## Activer un périmètre de recette

1. Appliquer les migrations jusqu’à `0008_quality_dossiers` dans une instance
   isolée. Provisionner le tenant et l’application dans PostgreSQL. La Gateway
   utilise le rôle `dsig_app`.
2. Créer des clés distinctes avec les scopes explicites `quality:submit`,
   `quality:read` ou `quality:decide`, selon le besoin. Le scope générique `*`
   ne donne aucun droit sur ces routes.
3. Monter un fichier d’autorisation en lecture seule et configurer
   `QUALITY_ACCESS_FILE` avec son chemin. Activer `QUALITY_API_ENABLED=1`
   uniquement pour le profil de recette désigné. L’overlay Compose Enterprise
   transmet ces variables à la Gateway et lit par défaut
   `secrets/quality-access.json` depuis le volume déjà monté en lecture seule.

```json
[
  {
    "tenant": "dsig-rec",
    "app": "kora-finance",
    "credential_id": "rec-producer-key-id",
    "actor": "rec-producer-01"
  },
  {
    "tenant": "dsig-rec",
    "app": "kora-finance",
    "credential_id": "rec-reviewer-key-id",
    "actor": "rec-reviewer-01",
    "approver": true
  }
]
```

Le fichier utilise les identifiants de clé authentifiés. Les clés restent dans
leur stockage habituel. Affecter à une même personne un identifiant `actor`
stable lorsqu’une clé est renouvelée. L’identifiant du demandeur et celui du
validateur doivent être distincts. L’application ne choisit aucun rôle dans une
requête. Une clé de décision doit disposer à la fois du scope `quality:decide`
et d’une attribution `approver` dans le fichier de recette. Un périmètre absent
du fichier reste désactivé. Un fichier absent ou invalide entraîne un refus
de l’API de qualité.

## Contrat et cycle de décision

| Méthode et route | Scope | Résultat |
|---|---|---|
| `POST /v1/quality/dossiers` | `quality:submit` | Évalue les candidats et soumet une version |
| `GET /v1/quality/dossiers/{dossier_id}` | `quality:read` | Relit l’évaluation soumise |
| `POST /v1/quality/dossiers/{dossier_id}/decision` | `quality:decide` | Enregistre l’approbation ou le rejet |
| `GET /v1/quality/dossiers/{dossier_id}/history` | `quality:read` | Relit le dossier et sa décision durable |

La soumission reçoit une `reference` opaque, une `version` positive, un
`policy_id` et les `candidates` structurés. Le producteur transmet la provenance
`ocr`, `rule` ou `llm` et peut lier la lecture à un numéro de page, une
méthode et un condensat d’extrait `evidence_sha256`. Le format prend
en charge `kora-finance.invoice` dans l’application `kora-finance` et
`guinea-tender.dao` dans `guinea-tender-ia`. Les données métier, les secrets et
les identifiants personnels restent hors des références et des codes libres.

Le serveur choisit l’identifiant du dossier et le jour d’évaluation. La réponse
renvoie les contrôles, les identifiants de champs et de points à traiter et
les références de page. PostgreSQL conserve ce résultat, l’empreinte de la
politique et le condensat de la soumission. Les candidats bruts, les valeurs
normalisées et les extraits textuels restent côté producteur. Le condensat soumis
au validateur lie le dossier et sa version, ses candidats, la politique, son
auteur et l’évaluation conservée. Le journal d’audit contient la décision,
le condensat et les métadonnées nécessaires au rapprochement.

Une première soumission répond `201`. Un rejeu identique par le même acteur
répond `200` et rend le dossier existant. Une version modifiée répond `409`.
Les dates et montants issus d’un scan déclenchent un point de validation
`verify_ocr_original` par champ. Ils restent absents de `validated_fields`
avant validation. Une divergence entre candidats automatiques bloque le rapport.
L’application présente la pièce originale et les extraits correspondants au
validateur, qui confirme chaque point concerné.

Pour une correction humaine, le producteur soumet une nouvelle version avec
`previous_digest`, le même `document_sha256` que la version précédente et
`corrections`. Chaque correction lie le champ corrigé, sa valeur, sa page et
le condensat de la preuve. Le validateur distinct examine explicitement le point
`human_correction`. Une version supplantée reste consultable dans l’historique
avec `is_current=false` et toute nouvelle décision reçoit `quality_version_superseded`.
Un consommateur exige une décision approuvée opportune pour la version et le
condensat courants avant tout engagement métier.

Le validateur transmet le `digest` affiché, `approve` et, si nécessaire, les
identifiants de points dans `acknowledged`. Un rejet exige un `reason_code`
court, par exemple `total_mismatch`.
Un rapport bloquant ne peut être approuvé. Le journal V31 accepte une seule
décision par version et permet le rejeu idempotent du premier résultat.
L’API ferme la prise de décision au bout de 365 jours, en cohérence avec
le délai minimal de rétention de l’audit. Les métadonnées de dossier restent
consultables tant que l’exploitation les conserve. L’effacement tenant via
`tenant_purge_data` supprime aussi les versions de dossiers en PostgreSQL,
pour toutes ses applications. Le journal de décision garde les délais de
rétention d’audit existants. L’effacement ne peut pas être exécuté par une
clé applicative.

## SDK et vérification

Les SDK côté serveur exposent `quality_submit` / `qualitySubmit`,
`quality_dossier` / `qualityDossier`, `quality_decide` / `qualityDecide`
et `quality_history` / `qualityHistory`. Utiliser des clients distincts pour
la clé du producteur et celle du validateur. Au moment de la décision,
l’application affiche les pièces et valeurs de la version immuable identifiée
par le couple `reference` / `version`.

```bash
python scripts/export_openapi.py
python scripts/gen_sdk_types.py
python -m pytest -m integration -q tests/integration/test_p01_quality_api.py
npm --prefix sdk/typescript test
DSIG_TEST_TS_QUALITY=1 python -m pytest -m integration -q tests/integration/test_p01_quality_api.py
```

Les tests P01 demandent `TEST_OWNER_DATABASE_URL` vers une base jetable.
Ils vérifient la reprise sur PostgreSQL, la RLS, les scopes, l’interdiction
d’auto-validation, les conflits de version et l’indisponibilité du journal.
La qualification entre deux applications et l’activation en production restent
des étapes de recette distinctes.
