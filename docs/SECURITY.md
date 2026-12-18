# Sécurité — contrôles en place et preuves

| Menace | Contrôle | Preuve automatisée |
|---|---|---|
| Accès sans clé / clé invalide | Bearer + SHA-256 en temps constant, fail-closed | `tests/security` (toutes les routes découvertes automatiquement) |
| Élévation de droits | Scopes par clé, vérifiés sur chaque route | `test_every_non_public_route_enforces_a_scope` |
| Fuite inter-clients (API) | Tenant issu de la clé uniquement ; champs inconnus refusés | `test_tenant_identity_comes_only_from_the_key`, V04 `test_tenant_isolation` |
| Fuite inter-clients (base) | RLS PostgreSQL, rôle sans BYPASSRLS, FK composites | `tests/integration/test_v03_postgres.py` (PostgreSQL réel) |
| Fuite inter-clients (RAG) | RLS + filtre explicite ; rien d'un autre tenant dans le prompt | `tests/integration/test_v06_rag.py` |
| Injection de prompt via documents | Sources balisées, balises imitées neutralisées, consigne système | `tests/unit/test_rag_unit.py` (réduction du risque, **pas une garantie**) |
| Valeur fausse tirée d'un document piégé ou périmé | `grounded: false` avec `contested_value` si une autre source contredit la valeur, `suspect_source` si la source citée donne des ordres au modèle | `tests/unit/test_rag_trust.py`, banc `injection_eval.py` (modèles réels) |
| Fichiers malveillants | Signature d'octets, bombes zip/images, macros, traversée, processus isolé | `tests/integration/test_v05_ocr.py` |
| Saturation du VPS | 1 inférence et 1 OCR à la fois, files bornées, 429, quotas de jobs, pause worker si RAM basse | `tests/unit`, `tests/integration/test_v04_queue.py` |
| Fuite de secrets dans les logs | Journal d'audit sans contenu ni clé | `test_api_keys_and_prompts_never_logged` |
| Secrets dans le dépôt | gitleaks sur tout l'historique | job `supply-chain` |
| Dépendances vulnérables | pip-audit (app + ML), Trivy (image), Dependabot | jobs `supply-chain`, `ml`, `deploy-assets` |
| Licences incompatibles | pip-licenses (GPL/AGPL/SSPL/NC refusées) | jobs `supply-chain`, `ml` |
| Artefact ML piégé | Manifeste signé HMAC + SHA-256 avant `joblib.load` | `tests/ml/test_ml.py` |
| Exposition réseau | 127.0.0.1 uniquement, Ollama/PG/Valkey sans port publié, pas de CORS | `scripts/05-security.sh`, `test_no_cors_and_hardening_headers` |
| Fuite de données vers Internet | Ollama sur un réseau interne seul, passerelle sans traduction d'adresse ; accès ouvert seulement pendant `03-models.sh` | `scripts/05-security.sh` (essai réel depuis la passerelle), exécuté par `ovh-rehearsal` |
| Conteneurs | non-root, read-only, cap_drop ALL, no-new-privileges | smoke CI + `05-security.sh` |
| Fournisseur IA payant | Aucun ; test qui interdit les endpoints commerciaux dans le code | `test_no_paid_provider_or_external_ai_endpoint_in_code` |

## Limites connues (non couvertes)

- Pas de test d'intrusion externe ni de revue par un tiers.
- Une valeur fausse que rien ne contredit dans les sources fournies n'est pas détectée.
- L'injection de prompt n'est qu'atténuée ; un petit modèle (0,6B) peut encore suivre une consigne cachée.
- Les clés sont stockées hachées mais le fichier n'est pas chiffré au repos ; pas de gestionnaire de secrets.
- Pas de WAF / TLS dans ce dépôt : la terminaison TLS reste sur Caddy (non modifié).
- Aucune donnée réelle d'un client n'a été utilisée pour les tests.
