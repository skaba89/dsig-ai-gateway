"""V27 gouvernance des approbations contre PostgreSQL réel (RLS, ajout seul) et Valkey.

Rôle applicatif ``dsig_app`` (NOBYPASSRLS) pour la passerelle, propriétaire pour
les contrôles d'exploitation. Aucune donnée réelle : tenants et acteurs synthétiques.
"""
from __future__ import annotations

import os
import subprocess
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import fakeredis
import pytest
from gateway.queue import JobQueue
from gateway.workflows import (
    ApprovalStep,
    AuditUnavailable,
    PostgresWorkflowAudit,
    Reviewer,
    RunStatus,
    WorkflowBusy,
    WorkflowConflict,
    WorkflowDefinition,
    WorkflowEngine,
    WorkflowForbidden,
    WorkflowScope,
)
from redis import Redis
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

pytestmark = pytest.mark.integration
OWNER_URL = os.getenv("TEST_OWNER_DATABASE_URL")
REDIS_URL = os.getenv("TEST_REDIS_URL")
APP_DIR = Path(__file__).resolve().parents[2] / "app"
if not OWNER_URL:
    pytest.skip("TEST_OWNER_DATABASE_URL absent", allow_module_level=True)

A = WorkflowScope(tenant="gov-a", app="kora-finance")
B = WorkflowScope(tenant="gov-b", app="kora-finance")
ROLE = "workflow-approver"
DEFINITION = WorkflowDefinition(id="paiement", version=2, steps=(ApprovalStep(id="validation"),))


def person(actor, *roles, tenant=A.tenant):
    return Reviewer(tenant=tenant, actor=actor, roles=frozenset(roles or (ROLE,)))


@pytest.fixture(scope="module")
def db():
    env = {**os.environ, "MIGRATION_DATABASE_URL": OWNER_URL}
    for step in (("downgrade", "base"), ("upgrade", "head")):
        subprocess.run([sys.executable, "-m", "alembic", "-c", str(APP_DIR / "alembic.ini"), *step],  # noqa: S603
                       check=True, env=env, cwd=APP_DIR)
    owner = create_engine(OWNER_URL)
    with owner.begin() as c:
        c.execute(text("ALTER ROLE dsig_app LOGIN PASSWORD 'test-app-pw'"))
        for scope in (A, B):
            c.execute(text("INSERT INTO tenants (slug, name) VALUES (:s, :s)"), {"s": scope.tenant})
    app = create_engine(make_url(OWNER_URL).set(username="dsig_app", password="test-app-pw"))
    yield owner, app
    app.dispose()
    owner.dispose()


@pytest.fixture
def redis():
    client = Redis.from_url(REDIS_URL) if REDIS_URL else fakeredis.FakeRedis()
    yield client
    client.close()


def make_engine(redis, audit, prefix):
    engine = WorkflowEngine(JobQueue(redis, prefix=prefix), allowed_jobs=frozenset(), audit=audit)
    for scope in (A, B):
        engine.register(scope, DEFINITION)
    return engine


@pytest.fixture
def gw(db, redis):
    _, app = db
    prefix = f"test:v27gov:{uuid.uuid4().hex}:"
    engine = make_engine(redis, PostgresWorkflowAudit(app), prefix)
    yield engine
    keys = list(redis.scan_iter(match=prefix + "*"))
    if keys:
        redis.delete(*keys)


def waiting(engine, scope=A, key=None):
    run = engine.start(scope, DEFINITION.id, DEFINITION.version, trigger="event",
                       trigger_key=key or uuid.uuid4().hex, inputs={"montant": "118000"},
                       requested_by="demandeur", correlation_id="corr-start")
    assert engine.advance(scope, run.id).status is RunStatus.WAITING_APPROVAL
    return run


def rows(owner, tenant, run_id):
    with owner.begin() as c:
        c.execute(text("SELECT set_config('app.tenant_id', (SELECT id FROM tenants WHERE slug = :s)::text, true)"),
                  {"s": tenant})
        return c.execute(text("SELECT action, actor, request_id, detail, occurred_at FROM audit_log "
                              "WHERE detail->>'run_id' = :r ORDER BY id"), {"r": run_id}).all()


def test_authorized_decision_is_persisted_with_governance_fields_in_utc(db, gw):
    owner, _ = db
    run = waiting(gw)
    gw.review(A, run.id, "validation", reviewer=person("valideur"), approve=True,
              reason="pièces conformes, token=abc123", correlation_id="req-42")
    stored = rows(owner, A.tenant, run.id)
    assert [r.action for r in stored] == ["workflow.started", "workflow.decision"]
    decision = stored[1]
    assert (decision.actor, decision.request_id) == ("valideur", "req-42")
    assert {k: decision.detail[k] for k in ("workflow_id", "workflow_version", "requester", "approver",
                                            "decision", "code", "transition")} == {
        "workflow_id": "paiement", "workflow_version": 2, "requester": "demandeur", "approver": "valideur",
        "decision": "approved", "code": "authorized", "transition": "running"}
    assert "abc123" not in decision.detail["reason"]  # secret masqué
    assert decision.occurred_at.utcoffset().total_seconds() == 0  # horodatage UTC (timestamptz)
    assert "118000" not in str(stored[0].detail)  # entrées jamais écrites, empreinte seule


def test_forbidden_attempts_are_persisted_and_refused(db, gw):
    owner, _ = db
    run = waiting(gw)
    for reviewer, code in ((person("demandeur"), "self_approval"),
                           (person("valideur", tenant=B.tenant), "tenant_mismatch"),
                           (person("stagiaire", "lecteur"), "missing_role")):
        with pytest.raises(WorkflowForbidden, match=code):
            gw.review(A, run.id, "validation", reviewer=reviewer, approve=True)
    denied = [r for r in rows(owner, A.tenant, run.id) if r.action == "workflow.approval_denied"]
    assert [r.detail["code"] for r in denied] == ["self_approval", "tenant_mismatch", "missing_role"]
    assert gw.get(A, run.id).status is RunStatus.WAITING_APPROVAL


def test_history_is_tenant_isolated_by_rls(db, gw):
    _, app = db
    run = waiting(gw)
    gw.review(A, run.id, "validation", reviewer=person("valideur"), approve=True)
    assert len(gw.history(A, run.id)) == 2
    assert gw.history(B, run.id) == []  # même identifiant d'exécution, autre tenant : rien
    with pytest.raises(LookupError):
        gw.review(B, run.id, "validation", reviewer=person("valideur", tenant=B.tenant), approve=True)


def test_audit_log_cannot_be_altered(db, gw):
    owner, app = db
    run = waiting(gw)
    gw.review(A, run.id, "validation", reviewer=person("valideur"), approve=True)
    for stmt in ("UPDATE audit_log SET actor = 'x'", "DELETE FROM audit_log"):
        with pytest.raises(DBAPIError, match="permission denied"), app.begin() as c:
            c.execute(text(stmt))
    tid_sql = "SELECT set_config('app.tenant_id', (SELECT id FROM tenants WHERE slug = 'gov-a')::text, true)"
    for stmt in ("UPDATE audit_log SET actor = 'x'", "DELETE FROM audit_log"):
        with pytest.raises(DBAPIError, match="append-only"), owner.begin() as c:
            c.execute(text(tid_sql))
            c.execute(text(stmt))
    with pytest.raises(DBAPIError, match="append-only"), owner.begin() as c:  # même pendant une purge
        c.execute(text(tid_sql))
        c.execute(text("SELECT set_config('app.audit_retention_days', '365', true)"))
        c.execute(text("UPDATE audit_log SET actor = 'x'"))


def test_database_refuses_a_second_decision_even_without_valkey(db, gw, redis):
    owner, app = db
    run = waiting(gw, key="evt-unique")
    gw.review(A, run.id, "validation", reviewer=person("valideur"), approve=True)
    # Second processus, état Valkey perdu : l'exécution recréée (même événement) retrouve la
    # décision durable ; aucune seconde décision ne peut être enregistrée.
    # Même déploiement (même préfixe Valkey : l'identifiant d'exécution en dépend), clés perdues.
    redis.delete(*redis.scan_iter(match=gw.queue.p + "*"))
    lost = make_engine(redis, PostgresWorkflowAudit(app), gw.queue.p)
    replay = lost.start(A, DEFINITION.id, DEFINITION.version, trigger="event", trigger_key="evt-unique",
                        inputs={"montant": "118000"}, requested_by="demandeur")
    assert replay.id == run.id
    after = lost.advance(A, run.id)
    assert after.status is RunStatus.RUNNING and after.history[-1].kind == "approved_restored"
    stored = PostgresWorkflowAudit(app).record(A.tenant, _decision(run.id, "autre", "rejected"))
    assert (stored["approver"], stored["decision"]) == ("valideur", "approved")  # la première l'emporte
    decisions = [r for r in rows(owner, A.tenant, run.id) if r.action == "workflow.decision"]
    assert [r.actor for r in decisions] == ["valideur"]


def _decision(run_id, approver, decision):
    from gateway.workflows import AuditEntry
    return AuditEntry(action="workflow.decision", actor=approver, workflow_id=DEFINITION.id,
                      workflow_version=DEFINITION.version, run_id=run_id, requester="demandeur",
                      step_id="validation", approver=approver, decision=decision, code="authorized")


@pytest.mark.parametrize("loss", ["expiry", "restart"])
def test_valkey_loss_keeps_postgres_history(db, gw, loss):
    owner, _ = db
    run = waiting(gw)
    gw.review(A, run.id, "validation", reviewer=person("valideur"), approve=True)
    if loss == "expiry":
        gw.redis.delete(gw._run_key(A, run.id))
    else:  # redémarrage sans persistance : toutes les clés de cette instance disparaissent
        keys = list(gw.redis.scan_iter(match=gw.queue.p + "*"))
        gw.redis.delete(*keys)
    assert gw.get(A, run.id) is None
    assert [h["action"] for h in gw.history(A, run.id)] == ["workflow.started", "workflow.decision"]
    assert len(rows(owner, A.tenant, run.id)) == 2


def test_failed_transaction_never_reports_an_approval(db, gw, monkeypatch):
    _, app = db
    run = waiting(gw)
    # Contrainte violée dans la transaction d'audit (tenant inexistant) : annulation complète.
    monkeypatch.setattr(gw.audit, "_tenant", lambda slug: uuid.uuid4())
    with pytest.raises(AuditUnavailable):
        gw.review(A, run.id, "validation", reviewer=person("valideur"), approve=True)
    assert gw.get(A, run.id).status is RunStatus.WAITING_APPROVAL
    # Base injoignable : même résultat.
    gw.audit = PostgresWorkflowAudit(create_engine(make_url(str(app.url)).set(
        password="wrong", port=1), connect_args={"connect_timeout": 1}))
    with pytest.raises(AuditUnavailable):
        gw.review(A, run.id, "validation", reviewer=person("valideur"), approve=True)
    assert gw.get(A, run.id).status is RunStatus.WAITING_APPROVAL
    gw.audit = PostgresWorkflowAudit(app)  # reprise : la même demande aboutit une seule fois
    assert gw.review(A, run.id, "validation", reviewer=person("valideur"), approve=True).status is RunStatus.RUNNING
    assert gw.review(A, run.id, "validation", reviewer=person("valideur"), approve=True).status is RunStatus.RUNNING


def test_concurrent_approvals_from_separate_gateways(db, redis, gw):
    owner, app = db
    run = waiting(gw)
    gateways = [make_engine(redis, PostgresWorkflowAudit(app), gw.queue.p) for _ in range(4)]
    barrier = Barrier(4)

    def decide(args):
        engine, name = args
        barrier.wait(10)
        try:
            return engine.review(A, run.id, "validation", reviewer=person(name), approve=True)
        except (WorkflowBusy, WorkflowConflict) as exc:
            return exc

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(decide, zip(gateways, ["v1", "v2", "v3", "v4"], strict=True)))
    decisions = [r for r in rows(owner, A.tenant, run.id) if r.action == "workflow.decision"]
    assert len(decisions) == 1
    assert gw.get(A, run.id).steps["validation"].reviewer == decisions[0].actor


def test_retention_is_configurable_bounded_and_traced(db):
    owner, app = db
    with owner.begin() as c:
        c.execute(text("SELECT set_config('app.tenant_id', (SELECT id FROM tenants WHERE slug = 'gov-b')::text, true)"))
        c.execute(text("INSERT INTO audit_log (tenant_id, actor, action, detail, occurred_at) VALUES "
                       "(current_setting('app.tenant_id')::uuid, 'ancien', 'workflow.approval_denied', "
                       "'{\"run_id\": \"old\"}', now() - interval '400 days'), "
                       "(current_setting('app.tenant_id')::uuid, 'recent', 'workflow.approval_denied', "
                       "'{\"run_id\": \"new\"}', now() - interval '10 days')"))
    with pytest.raises(DBAPIError, match="trop courte"), owner.begin() as c:
        c.execute(text("SELECT audit_retention_purge(30)"))
    with pytest.raises(DBAPIError, match="permission denied"), app.begin() as c:
        c.execute(text("SELECT audit_retention_purge(365)"))
    with owner.begin() as c:
        assert c.execute(text("SELECT audit_retention_purge(365)")).scalar() == 1
    left = rows(owner, B.tenant, "old") + rows(owner, B.tenant, "new")
    assert [r.actor for r in left] == ["recent"]
    with owner.begin() as c:
        c.execute(text("SELECT set_config('app.tenant_id', (SELECT id FROM tenants WHERE slug = 'gov-b')::text, true)"))
        traced = c.execute(text("SELECT detail FROM audit_log WHERE action = 'audit.retention_purge'")).all()
    assert [t.detail for t in traced] == [{"rows": 1, "days": 365}]


def test_durable_cancellation_survives_valkey_loss(db, gw):
    owner, _ = db
    run = waiting(gw, key="evt-cancel")
    gw.cancel(A, run.id, actor="superviseur", reason="doublon")
    gw.redis.delete(*gw.redis.scan_iter(match=gw.queue.p + "*"))
    for scope in (A, B):
        gw.register(scope, DEFINITION)
    reborn = gw.start(A, DEFINITION.id, DEFINITION.version, trigger="event", trigger_key="evt-cancel",
                      inputs={"montant": "118000"}, requested_by="demandeur")
    assert reborn.id == run.id and reborn.status is RunStatus.CANCELLED
    with pytest.raises(WorkflowConflict):
        gw.review(A, run.id, "validation", reviewer=person("valideur"), approve=True)
    assert [r.action for r in rows(owner, A.tenant, run.id)] == ["workflow.started", "workflow.cancelled"]


def test_truncate_is_refused_even_for_the_owner(db):
    owner, app = db
    with pytest.raises(DBAPIError, match="append-only"), owner.begin() as c:
        c.execute(text("TRUNCATE audit_log"))
    with pytest.raises(DBAPIError, match="permission denied"), app.begin() as c:
        c.execute(text("TRUNCATE audit_log"))
