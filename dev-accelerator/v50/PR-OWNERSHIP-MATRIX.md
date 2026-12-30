# Propriété des PR

La liste exacte des fichiers est dans [owners.json](../owners.json), contrôlée par `lanes.py`.

| Ordre | PR | Branche | Lots | Dépend de |
|---|---|---|---|---|
| 1 | #258 | `fix/devacc-v48-py310-couverture` | correctif V4.8 | – |
| 2 | #259, PR-02 | `feature/devacc-v50-compromised-key-registry` | P06–P10 | #258 |
| 3 | #260, PR-01 | `feature/devacc-v50-update-signature-guard` | P01–P05 | #259 |
| 4 | #261, PR-03 | `feature/devacc-v50-agent-session-audit` | P11–P15 | #258 |
| 4 | #262, PR-04 | `feature/devacc-v50-memory-change-guard` | P16–P20 | #258 |
| 4 | #263, PR-05 | `feature/devacc-v50-skill-evidence-gate` | P21–P25 | #258 |
| 4 | #264, PR-06 | `feature/devacc-v50-financial-reconciliation-qa` | P26–P30 | #258 |
| 5 | #265, PR-07 | `feature/devacc-v50-integration` | intégration | toutes |

Toutes visent `main`, en brouillon. Fusionner avec un **commit de fusion**, pas en « squash » : les branches partagent
des commits, et un squash créerait des conflits. `dsig.py`, `owners.json`, `devsec/qualify.py` et les workflows ne sont
modifiés que par #265. Les PR #251 à #256 appartiennent à Dependabot.
