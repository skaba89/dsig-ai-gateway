# Workflows V27

Le moteur Python orchestre des travaux de la file Valkey existante. Une définition
numérotée est immuable dans le périmètre du tenant et de l’application. Chaque
exécution conserve sa définition, ses données d’entrée, les transitions datées
et l’identité du réviseur pour les approbations et les rejets.

## Utilisation côté serveur

Le serveur déduit le tenant et l’application de l’identité authentifiée. Il
autorise les opérations sur ce périmètre et vérifie le rôle du réviseur avant
d’appeler `review`. Le serveur choisit les types de travaux autorisés au
démarrage et n’enregistre que des définitions de confiance. Les identifiants
d’événements et de demandes doivent rester stables pendant les retries.

```python
from gateway.contracts import JobType
from gateway.queue import JobQueue
from gateway.workflows import (
    ApprovalStep, JobStep, PostgresWorkflowAudit, Reviewer, Source, WorkflowDefinition,
    WorkflowEngine, WorkflowScope,
)

# redis_client utilise des réponses binaires et des délais réseau bornés.
# app_engine : moteur SQLAlchemy du rôle dsig_app (RLS). Sans journal durable,
# toute approbation est refusée (AuditUnavailable).
engine = WorkflowEngine(JobQueue(redis_client), allowed_jobs=frozenset({JobType.ML_FORECAST}),
                        audit=PostgresWorkflowAudit(app_engine))
scope = WorkflowScope(tenant="dsig-rec", app="kora-finance")
definition = WorkflowDefinition(id="forecast-review", version=1, steps=(
    ApprovalStep(id="review", required_role="daf"),
    JobStep(
        id="forecast",
        after=("review",),
        job_type=JobType.ML_FORECAST,
        bindings={"series": Source(path=("weekly_totals",))},
    ),
))

engine.register(scope, definition)
run = engine.start(
    scope, definition.id, definition.version, trigger="event", trigger_key=event_id,
    inputs={"weekly_totals": approved_source_series},
    requested_by=authenticated_user_id, correlation_id=request_id,
)
engine.advance(scope, run.id)

# Identité, tenant et rôles issus de l'authentification du serveur appelant.
reviewer = Reviewer(tenant=scope.tenant, actor=reviewer_id, roles=frozenset(reviewer_roles))
engine.review(scope, run.id, "review", reviewer=reviewer, approve=True,
              reason="pièces vérifiées", correlation_id=request_id)
engine.advance(scope, run.id)
```

Le pilote appelle périodiquement `advance(scope, run.id)` jusqu’à un état
terminal et conserve l’identifiant d’exécution pour reprendre après une
interruption. Un worker compatible avec le type de travail doit traiter la
file. Une instance concurrente peut renvoyer `WorkflowBusy`. Le pilote
réessaie avec un délai borné. Un rejet humain, une expiration ou un travail en
DLQ termine l’exécution.

Une étape peut dépendre de plusieurs étapes. Elle peut aussi déclarer une
condition d’égalité JSON qui lit les entrées ou le résultat d’une dépendance
directe. Une condition fausse saute l’étape et ses dépendants, y compris les
actions placées derrière une approbation conditionnelle. Les liaisons de
payload lisent des clés d’objets déclarées. Une clé requise absente termine
l’exécution en échec. La définition contient au maximum 20 étapes. La
définition, les entrées et chaque payload ou résultat sont limités à 32 Kio.

## Politique d’approbation (V27, gouvernance)

La politique fait partie de la définition versionnée et immuable : modifier une
politique impose une nouvelle version.

| Paramètre de `ApprovalStep` | Défaut | Effet |
|---|---|---|
| `required_role` | `workflow-approver` | Rôle exigé du réviseur, ou du délégant pour une décision déléguée (RBAC). |
| `allow_self_approval` | `false` | Le demandeur (`requested_by`) ne peut pas approuver sa propre exécution, ni directement ni par une délégation qu’il aurait donnée. |
| `allow_delegation` | `true` | Accepte une `Delegation` vérifiée par le serveur appelant. |

Le serveur appelant authentifie la personne et transmet un `Reviewer` : son tenant,
ses rôles et, le cas échéant, une `Delegation` (délégant, délégué, rôles, workflow
optionnel, fenêtre de validité) avec les rôles du délégant qu’il a vérifiés. Le
moteur ne fait confiance qu’à ces informations : il ne les invente pas.

Refus, avec un code stable, sans changement de l’exécution :

| Code | Cas |
|---|---|
| `tenant_mismatch` | Réviseur d’un autre tenant (une autre portée ne trouve même pas l’exécution). |
| `self_approval` | Demandeur qui approuve, directement ou par délégation donnée par lui-même. |
| `missing_role` | Rôle requis absent et aucune délégation. |
| `delegation_not_allowed`, `delegation_not_for_reviewer`, `delegation_out_of_scope`, `delegation_expired`, `delegation_missing_role` | Délégation refusée, hors périmètre, expirée, ou délégant sans le rôle. |

Chaque refus lève `WorkflowForbidden(code)` **après** écriture d’une ligne
`workflow.approval_denied` dans le journal d’audit.

## Traçabilité durable

`audit_log` (PostgreSQL, RLS forcée, ajout seul) reçoit, **avant** toute écriture
dans Valkey : `workflow.started`, `workflow.decision`, `workflow.approval_denied`
et `workflow.cancelled`. Chaque ligne contient l’identifiant du workflow et sa
version, l’exécution, le demandeur, l’approbateur (et le délégant), la décision,
le code de politique, le motif (borné à 500 caractères, jetons et secrets masqués),
l’état résultant et le Correlation ID (`request_id`). L’horodatage est celui de la
base (`timestamptz`, UTC). Les entrées de l’exécution ne sont jamais écrites, seule
leur empreinte SHA-256 l’est.

- **Audit obligatoire** : si l’écriture échoue (base injoignable, transaction
  annulée), `review` lève `AuditUnavailable` et l’exécution reste en attente.
  Une approbation n’est jamais considérée comme acquise sans sa ligne durable.
  Un moteur sans journal refuse toute approbation.
- **Une seule décision par étape** : un index unique partiel (migration 0007)
  porte sur (tenant, action, exécution, étape) pour le démarrage, la décision et
  l’annulation. Une reprise est idempotente. Une décision différente arrivée après
  une interruption ou une perte de Valkey est refusée (`WorkflowConflict`) : la
  décision durable est réappliquée.
- **Perte de Valkey** (expiration ou redémarrage sans persistance) :
  `engine.history(scope, run_id)` relit l’historique dans PostgreSQL. Relancer la
  même occurrence (`trigger_key` identique, mêmes entrées et même demandeur)
  recrée l’exécution : l’étape d’approbation reprend la décision durable
  (`approved_restored` / `rejected_restored`) sans la redemander. L’identifiant
  d’exécution dépend du préfixe Valkey du déploiement, qui doit rester stable.
- **Annulation durable** : `cancel` exige le journal et l’écrit avant Valkey. Une
  exécution annulée renaît annulée si elle est recréée après une perte de Valkey,
  et une annulation dont l’écriture Valkey a été interrompue est appliquée au
  prochain `advance` ou `review` : aucune approbation ni aucun travail ne passe
  sur une exécution que le journal dit annulée. Une exécution recréée garde son
  délai d’origine (pas de délai neuf).
- **Base lente** : chaque écriture d’audit est bornée (`statement_timeout` et
  `lock_timeout` à 5 s), bien en deçà du bail Valkey de 30 s.
- **Rétention** : `RETENTION_AUDIT_DAYS` (défaut 3 650 jours, plancher de
  365 jours imposé en base), appliquée par `scripts/31-retention.sh` via
  `audit_retention_purge` (propriétaire seul). Le paramètre de session
  `app.audit_retention_days` peut être posé par n’importe quelle session, mais il
  n’ouvre rien seul : seul le propriétaire a le droit DELETE. `TRUNCATE` est
  refusé à tous. Voir `docs/RETENTION.md`.

## Exploitation et limites de l’incrément

- Utiliser un Valkey persistant, réservé au backend et soumis aux règles de
  sauvegarde de la Gateway. Le moteur conserve chaque exécution pendant son
  délai maximal plus sept jours, à partir de sa création. Les versions
  enregistrées restent disponibles. Les définitions doivent exclure les
  secrets et les pièces de dossier.
- La file fournit les retries, le rattrapage de bail et la DLQ. La clé
  d’idempotence par exécution et étape rapproche une soumission de son
  checkpoint au redémarrage, dans la fenêtre de rétention de la file. Les
  handlers doivent rester rejouables et rendre leurs effets idempotents.
- Le moteur cesse de soumettre de nouvelles étapes après une annulation ou
  un timeout. Valkey peut mutualiser des jobs de contenu identique au sein
  d’un tenant. Les jobs déjà soumis continuent donc sous la politique de la file.
- `trigger="event"` et `trigger="schedule"` enregistrent la provenance
  d’une occurrence reçue. Le consommateur d’événements, le planificateur, la
  boucle de pilotage déployable, les routes HTTP, les notifications et les
  webhooks restent à raccorder. **Ne pas exposer le moteur par l’API en
  production** avant la relecture indépendante de cette gouvernance et la
  qualification sur la cible.
- Le test d’intégration V27 utilise Valkey et des soumissions, baux et
  transitions réels. Il simule la sortie du calcul métier au niveau du worker
  pour rendre reproductibles les scénarios d’interruption et de reprise.

## Vérification

```powershell
python -m pytest -q -m "not integration" tests/integration/test_v27_workflows.py
$env:TEST_REDIS_URL = 'redis://127.0.0.1:26379/12'
python -m pytest -v -m integration tests/integration/test_v27_workflows.py
python -m pytest -q tests/unit/test_workflow_governance.py
$env:TEST_OWNER_DATABASE_URL = 'postgresql+psycopg://dsig_owner:<mot-de-passe-local>@127.0.0.1:5432/dsig_gateway'
python -m pytest -v -m integration tests/integration/test_v27_governance.py
```
