# Intégrations DSIG — contrats initiaux (Phase 5)

Principe commun : **chaque application appelle la Gateway depuis son backend**,
avec une clé dédiée (`scripts/keys.py add <tenant> <app> <scopes…>`) stockée
dans ses secrets serveur. **Aucune clé dans un frontend**, aucun appel
navigateur → Gateway (la Gateway n'émet pas d'en-têtes CORS, par conception).
Clients de référence : `sdk/python/dsig_gateway` et `sdk/typescript` (voir
`docs/SDK.md`).

| Application | Tenant (slug) | Scopes initiaux | Cas d'usage prévus | Endpoints | État |
|---|---|---|---|---|---|
| Kora Finance | `kora-finance` | `chat`, `documents:write`, `jobs:read`, `jobs:write` | lecture de pièces justificatives, risque de défaut (V07), anomalies de transactions | `/v1/documents/extract`, `/v1/jobs` (`ml_classify`, `ml_anomaly`) | contrat prêt |
| Guinea Tender IA | `guinea-tender-ia` | `chat`, `rag:read`, `rag:write`, `documents:write` | analyse de DAO, questions sur appels d'offres avec citations | `/v1/rag/*` | contrat prêt |
| Gestion Scolaire Pro | `gestion-scolaire-pro` | `chat`, `documents:write` | extraction de bulletins/listes, aide à la rédaction | `/v1/documents/extract`, `/v1/chat` | **données synthétiques uniquement** (V16) ; données de mineurs : DPIA avant tout usage réel |
| MineFleet 360 | `minefleet-360` | `jobs:read`, `jobs:write` | anomalies carburant, affectation camions/chantiers (V10), prévision maintenance | `/v1/jobs` (`ml_anomaly`, `ml_optimize`, `ml_forecast`) | contrat prêt ; ML désactivé par défaut |
| MakitiPlus | `makitiplus` | `chat`, `jobs:read`, `jobs:write` | prévision de ventes, descriptions produits | `/v1/jobs` (`ml_forecast`), `/v1/chat` | contrat prêt |
| GuineaCare | `guineacare` | `documents:write`, `rag:read` | extraction de documents administratifs | `/v1/documents/extract` | **données synthétiques uniquement** (V16) ; données de santé : hébergement et consentement à valider avant tout usage réel |
| Agri360 Africa | `agri360-africa` | `jobs:read`, `jobs:write`, `rag:read` | prévision de rendement/prix, fiches techniques | `/v1/jobs` (`ml_forecast`), `/v1/rag/query` | contrat prêt |
| DSIG CRM/ERP | `dsig-crm-erp` | `chat`, `rag:read`, `rag:write`, `documents:write` | recherche documentaire interne, résumés | `/v1/rag/*`, `/v1/chat` | contrat prêt |
| GeoVision | `geovision` | `jobs:read`, `jobs:write` | anomalies de séries géospatiales | `/v1/jobs` (`ml_anomaly`) | contrat prêt ; vision (V09) **désactivée** |
| CodeRoute Guinée | `coderoute-guinee` | `chat`, `rag:read` | questions sur le code de la route avec citations | `/v1/rag/query` | contrat prêt |
| Rights360 Africa | `rights360-africa` | `rag:read`, `rag:write`, `documents:write` | recherche juridique avec citations | `/v1/rag/*` | contrat prêt |
| Prospecte LinkedIn | `prospecte-linkedin` | `chat` | rédaction de messages | `/v1/chat` | contrat prêt ; **respect des CGU LinkedIn et du RGPD à la charge de l'application** |
| Guinée Logistique | `guinee-logistique` | — | — | — | **SUSPENDUE** : aucune clé émise jusqu'à décision de réactivation |

## Provisionnement (par l'exploitant)

```bash
python3 scripts/keys.py add guinea-tender-ia gt-backend chat rag:read rag:write documents:write
# Profil Enterprise : créer aussi le tenant en base (RLS) avant d'utiliser /v1/rag.
```

## Points de vigilance par application

- Les tenants marqués données sensibles (santé, mineurs) ne doivent pas être
  activés sans validation juridique DSIG ; la Gateway ne fait pas de
  pseudonymisation automatique.
- Les sorties des modèles (0,6B) doivent être présentées comme des aides, avec
  validation humaine pour toute décision (crédit, santé, scolarité).

## Adaptateurs V16 (`sdk/python/dsig_gateway/integrations`)

Règle : **chaque application fonctionne sans la passerelle.** `GatewayFeature.run()`
ne lève jamais d'exception vers l'application ; il renvoie un résultat dégradé
(`ok=False`, `reason`) et l'application garde son parcours habituel.

| Mécanisme | Comportement |
|---|---|
| Drapeau par application (`catalog.json`, ex. `DSIG_AI_KORA_FINANCE=1`) | **absent = désactivé** : aucun appel réseau |
| Guinée Logistique (`suspended`) | aucun appel possible, même drapeau positionné |
| GuineaCare, Gestion Scolaire Pro (`synthetic_only`) | exigent en plus `DSIG_AI_SYNTHETIC_DATA=1` (environnement de démonstration déclaré) |
| Passerelle injoignable, 5xx | `unavailable` ; coupe-circuit local ouvert après 3 échecs (60 s), puis un essai |
| Quota épuisé | `quota_exceeded`, sans ouvrir le coupe-circuit |
| Clé absente ou refusée | `unavailable` / `misconfigured`, consigné, jamais levé |

Adaptateurs prioritaires :

- **Kora Finance** (`kora_finance.py`) : lecture de pièces (OCR) ; détection
  d'anomalies par lot (`ml_anomaly`), rejouable sans doublon (clé d'idempotence
  = identifiant du lot), lots invalides refusés avant la file.
- **Guinea Tender IA** (`guinea_tender.py`) : une collection RAG par appel
  d'offres ; une réponse sans citation ou « information insuffisante » est
  renvoyée comme **non exploitable**.

Autres applications : `GatewayFeature` générique avec le cas d'usage du
tableau ci-dessus. Les dépôts des SaaS ne sont pas modifiés par ce lot :
l'intégration dans chaque application reste à faire, drapeau désactivé.

Recommandation de client pour un parcours interactif :
`GatewayClient.from_env(timeout_s=30, max_retries=1)`.
