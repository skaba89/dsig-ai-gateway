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
    ApprovalStep, JobStep, Source, WorkflowDefinition, WorkflowEngine, WorkflowScope,
)

# redis_client utilise des réponses binaires et des délais réseau bornés.
engine = WorkflowEngine(JobQueue(redis_client), allowed_jobs=frozenset({JobType.ML_FORECAST}))
scope = WorkflowScope(tenant="dsig-rec", app="kora-finance")
definition = WorkflowDefinition(id="forecast-review", version=1, steps=(
    ApprovalStep(id="review"),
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
)
engine.advance(scope, run.id)

# Appelé après la décision d’un réviseur autorisé dans le même périmètre.
engine.review(scope, run.id, "review", actor=reviewer_id, approve=True)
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
  boucle de pilotage déployable, les routes RBAC, les notifications, les
  webhooks et l’export de l’audit d’exploitation restent à raccorder.
- Le test d’intégration V27 utilise Valkey et des soumissions, baux et
  transitions réels. Il simule la sortie du calcul métier au niveau du worker
  pour rendre reproductibles les scénarios d’interruption et de reprise.

## Vérification

```powershell
python -m pytest -q -m "not integration" tests/integration/test_v27_workflows.py
$env:TEST_REDIS_URL = 'redis://127.0.0.1:26379/12'
python -m pytest -v -m integration tests/integration/test_v27_workflows.py
```
