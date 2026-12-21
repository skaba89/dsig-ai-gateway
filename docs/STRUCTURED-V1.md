# Sortie structurée v1 — `POST /v1/structured` (A01, proposition)

But : permettre aux applications DSIG (Kora Finance en premier) d'obtenir du modèle local un
**objet JSON conforme à un schéma connu**, avec refus explicite sinon. `/v1/chat` et
`/v1/chat/stream` ne changent pas.

## Ce que la route garantit

1. **Scope dédié `structured`**, distinct de `chat` : une clé de chat ne peut pas l'appeler.
2. **Admission par empreinte.** Le client envoie `schema_id`, `schema_version`, `json_schema` et
   `instructions` (la consigne système). La passerelle calcule le SHA-256 du schéma canonique
   (clés triées, sans espaces) et celui des instructions, puis les compare à une entrée du
   **registre opérateur** réservée au tenant de la clé. Différence = refus
   (`schema_mismatch`, `instructions_mismatch`) ; schéma inconnu ou réservé à un autre tenant =
   `schema_not_allowed`, la même réponse dans les deux cas. Le client ne peut donc pas faire
   passer une consigne ou un schéma libres : toute modification demande une nouvelle entrée
   validée par l'opérateur.
3. **Sous-ensemble de JSON Schema vérifiable** : `type`, objets **fermés**
   (`additionalProperties: false` obligatoire), `required`, tableaux (`items`, `minItems`,
   `maxItems`), `enum`, `const`, bornes numériques, longueurs, `anyOf`, `$ref` vers `#/$defs`,
   `format: date`. Tout autre mot-clé (`pattern`, `$ref` externe, `format: uri`…) est refusé
   (`schema_unsupported`). Profondeur ≤ 10, nœuds ≤ 400.
4. **Génération contrainte** : le schéma est transmis à Ollama (`format`), avec
   `temperature: 0`. La consigne est le seul message `system` ; le client n'envoie que des
   messages `user` / `assistant` (au plus 8, 16 000 caractères au total, le dernier de rôle `user`).
5. **Validation stricte de la sortie**, sans réparation : JSON valide, objet, aucune clé en
   double, aucun `NaN`/`Infinity`, types exacts (un booléen n'est pas un entier, `"150000"`
   n'est pas un nombre), dates réelles. Échec = `422 output_invalid`. Arrêt sur la limite de
   jetons (`done_reason: length`) = `422 output_truncated`. Les jetons consommés restent
   décomptés.
6. **Plafonds** : `max_tokens` demandé ≤ 2 048, ramené au minimum de la valeur de l'entrée du
   registre et de `AI_STRUCTURED_MAX_TOKENS_CAP` (1 024 par défaut).
7. **Modèle qualifié uniquement** : le routeur exige la tâche `structured` dans le registre des
   modèles (`models.json` ou `MODELS_FILE`). Aucun modèle ne la déclare aujourd'hui : la route
   répond `503 no_model_available` tant que la qualification A11 n'a pas désigné de modèle.
   Pas de repli automatique, pas de moteur cloud.
8. **Aucun outil exécuté.** La passerelle ne connaît ni SQL, ni shell, ni fonction métier ;
   l'application cliente revalide les valeurs (contrôles déterministes) avant toute écriture,
   et une écriture comptable reste soumise à validation humaine côté client.

## Activation (opérateur)

1. Qualifier un modèle pour la tâche (corpus A11) et l'ajouter à `tasks` de son entrée dans le
   registre des modèles.
2. Créer le registre (`AI_STRUCTURED_REGISTRY=/run/dsig/structured.json`) :

```json
{"version": 1, "schemas": [
  {"id": "kora.piece.v1", "version": 1, "tenants": ["kora-finance"],
   "schema_sha256": "<sha256 du schéma canonique>",
   "instructions_sha256": "<sha256 des instructions UTF-8>", "max_tokens": 512}
]}
```

   Un registre illisible ou invalide fait échouer le démarrage (pas d'admission partielle).
   Les empreintes se calculent avec `gateway.structured.fingerprint_schema` et
   `fingerprint_text`.
3. Donner à la clé de l'application le scope `structured`, en plus de ses scopes existants.

## Erreurs

| Code HTTP | `error.code` | Sens |
|---|---|---|
| 400 | `schema_not_allowed` | schéma ou version non enregistrés pour ce tenant |
| 400 | `schema_mismatch`, `instructions_mismatch` | empreinte différente du registre |
| 400 | `schema_unsupported` | mot-clé hors du sous-ensemble vérifiable |
| 400 | `model_not_allowed` | modèle demandé absent de `AI_ALLOWED_MODELS` |
| 422 | `validation_error` | requête hors contrat (rôle `system`, champ inconnu, tailles) |
| 422 | `output_invalid`, `output_truncated` | sortie du modèle refusée |
| 429 | `rate_limited`, `busy`, `quota_exceeded` | réessayer après `Retry-After` |
| 503 | `no_model_available`, `model_unavailable` | aucun modèle qualifié ou moteur indisponible |

## Limites connues

- Pas de `tool_calls` natifs : un orchestrateur côté client choisit l'outil dans un catalogue
  fermé à partir d'un champ `enum` du schéma. Un contrat d'outils versionné viendra séparément
  s'il est justifié par la qualification.
- Pas de clé d'idempotence ni de mode asynchrone dans cette version : pour un lot long, passer
  par `/v1/jobs` (à étendre) ; le client ne rejoue pas un appel en erreur 503 sans contrôle.
- La limite globale de corps de requête (`BODY_LIMIT_BYTES`, 32 Kio par défaut) s'applique.
- Le comportement réel d'un modèle (exactitude, latence, mémoire) n'est **pas** prouvé par les
  tests de ce dépôt, qui simulent Ollama : c'est l'objet de la qualification A11.

## Message système transmis au modèle

La passerelle compose le message système à partir de la consigne admise, suivie d'une
phrase fixe (`SCHEMA_PREAMBLE`) puis du schéma canonique (clés triées, sans espace :
les octets dont l'empreinte est enregistrée). La contrainte de grammaire d'Ollama
(`format`) impose la forme du JSON mais ne montre au modèle ni le rôle des champs ni
leurs descriptions.

Mesure du 21-12 sur Contabo (`qwen3:8b`, facture fictive de 991 200 GNF TTC, même
consigne) : sans le schéma dans le message, les trois montants sont rendus à `null`, le
type de pièce est faux et la date n'est pas au format demandé ; avec le schéma, tous les
champs sont justes. La latence (plusieurs minutes sur CPU) reste à qualifier à part.
