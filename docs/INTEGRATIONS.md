# Intégrations DSIG — contrats initiaux (Phase 5)

Principe commun : **chaque application appelle la Gateway depuis son backend**,
avec une clé dédiée (`scripts/keys.py add <tenant> <app> <scopes…>`) stockée
dans ses secrets serveur. **Aucune clé dans un frontend**, aucun appel
navigateur → Gateway (la Gateway n'émet pas d'en-têtes CORS, par conception).
Client de référence : `sdk/python/dsig_gateway` (retries 429/503 avec
`Retry-After`, clé d'idempotence automatique sur les jobs).

| Application | Tenant (slug) | Scopes initiaux | Cas d'usage prévus | Endpoints | État |
|---|---|---|---|---|---|
| Kora Finance | `kora-finance` | `chat`, `documents:write`, `jobs:read`, `jobs:write` | lecture de pièces justificatives, risque de défaut (V07), anomalies de transactions | `/v1/documents/extract`, `/v1/jobs` (`ml_classify`, `ml_anomaly`) | contrat prêt |
| Guinea Tender IA | `guinea-tender-ia` | `chat`, `rag:read`, `rag:write`, `documents:write` | analyse de DAO, questions sur appels d'offres avec citations | `/v1/rag/*` | contrat prêt |
| Gestion Scolaire Pro | `gestion-scolaire-pro` | `chat`, `documents:write` | extraction de bulletins/listes, aide à la rédaction | `/v1/documents/extract`, `/v1/chat` | contrat prêt ; **données de mineurs : DPIA avant activation** |
| MineFleet 360 | `minefleet-360` | `jobs:read`, `jobs:write` | anomalies carburant, affectation camions/chantiers (V10), prévision maintenance | `/v1/jobs` (`ml_anomaly`, `ml_optimize`, `ml_forecast`) | contrat prêt ; ML désactivé par défaut |
| MakitiPlus | `makitiplus` | `chat`, `jobs:read`, `jobs:write` | prévision de ventes, descriptions produits | `/v1/jobs` (`ml_forecast`), `/v1/chat` | contrat prêt |
| GuineaCare | `guineacare` | `documents:write`, `rag:read` | extraction de documents administratifs | `/v1/documents/extract` | contrat prêt ; **données de santé : hébergement et consentement à valider avant tout usage** |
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
