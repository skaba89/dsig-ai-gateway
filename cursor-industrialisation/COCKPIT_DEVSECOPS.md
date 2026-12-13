# Cockpit DevSecOps

`cockpit.load_snapshot` n'accepte que `fixture_kind=synthetic`. Une source `vps`, `vps-live`, `production` ou `codex-live` est refusée. Un secret dans une ligne est refusé.

Modules prévus : portefeuille, dépôts, pull requests, pipelines, versions, releases, artefacts, vulnérabilités, déploiements, approbations, rollbacks, historique, maturité, risques, documentation.

`render_html` produit une page locale qui rappelle le caractère synthétique. Elle n'est pas servie et n'est pas publiée.

Codex reste propriétaire du monitoring du VPS. Ce module n'ajoute pas de collecteur. Le branchement des mesures réelles est décrit dans `INTEGRATION_PLAN_CODEX.md` et reste fermé.
