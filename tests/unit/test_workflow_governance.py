"""V27 gouvernance des approbations : politique, audit d'abord, reprises.

Moteur réel sur fakeredis avec un journal en mémoire qui applique les mêmes règles
d'unicité que l'index PostgreSQL. Le comportement de la vraie base (RLS, ajout
seul, index unique, transactions) est couvert par
``tests/integration/test_v27_governance.py``."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import fakeredis
import pytest
from gateway.queue import JobQueue
from gateway.workflows import (
    ApprovalStep,
    AuditUnavailable,
    Delegation,
    Reviewer,
    RunStatus,
    WorkflowBusy,
    WorkflowConflict,
    WorkflowDefinition,
    WorkflowEngine,
    WorkflowForbidden,
    WorkflowScope,
    authorize,
)
from gateway.workflows.audit import clean_reason
from workflow_fakes import MemoryAudit

SCOPE = WorkflowScope(tenant="dsig-ci", app="kora-finance")
NOW = 1_800_000_000.0
ROLE = "workflow-approver"


def person(actor, *roles, tenant=SCOPE.tenant, **kw):
    return Reviewer(tenant=tenant, actor=actor, roles=frozenset(roles), **kw)


def delegation(delegator="chef", delegate="adjoint", **kw):
    return Delegation(**{"delegator": delegator, "delegate": delegate, "roles": frozenset({ROLE}),
                         "not_before": NOW - 60, "not_after": NOW + 3600, **kw})


@pytest.fixture
def env():
    redis = fakeredis.FakeRedis()
    queue = JobQueue(redis, prefix="test:gov:")
    audit = MemoryAudit()
    engine = WorkflowEngine(queue, allowed_jobs=frozenset(), clock=lambda: NOW, audit=audit)
    definition = WorkflowDefinition(id="paiement", version=3, steps=(ApprovalStep(id="validation"),))
    engine.register(SCOPE, definition)
    return engine, audit, redis


def waiting(engine, requester="demandeur", key="evt-1"):
    run = engine.start(SCOPE, "paiement", 3, trigger="event", trigger_key=key, inputs={"montant": "118000"},
                       requested_by=requester, correlation_id="corr-1")
    assert engine.advance(SCOPE, run.id).status is RunStatus.WAITING_APPROVAL
    return run


# --- politique (pure) -------------------------------------------------------------

STEP = ApprovalStep(id="validation")


@pytest.mark.parametrize("reviewer,expected", [
    (person("valideur", ROLE), (True, "authorized", None)),
    (person("demandeur", ROLE), (False, "self_approval", None)),
    (person("valideur", ROLE, tenant="autre-tenant"), (False, "tenant_mismatch", None)),
    (person("stagiaire"), (False, "missing_role", None)),
    (person("adjoint", delegation=delegation(), delegator_roles=frozenset({ROLE})),
     (True, "authorized_delegated", "chef")),
    (person("adjoint", delegation=delegation(not_after=NOW - 1, not_before=NOW - 99),
            delegator_roles=frozenset({ROLE})), (False, "delegation_expired", None)),
    (person("adjoint", delegation=delegation(), delegator_roles=frozenset()),
     (False, "delegation_missing_role", None)),
    (person("intrus", delegation=delegation(), delegator_roles=frozenset({ROLE})),
     (False, "delegation_not_for_reviewer", None)),
    (person("adjoint", delegation=delegation(workflow_id="autre"), delegator_roles=frozenset({ROLE})),
     (False, "delegation_out_of_scope", None)),
    # Le demandeur ne peut pas approuver « par procuration » de lui-même.
    (person("adjoint", delegation=delegation(delegator="demandeur"), delegator_roles=frozenset({ROLE})),
     (False, "self_approval", None)),
])
def test_policy_matrix(reviewer, expected):
    verdict = authorize(STEP, SCOPE, "paiement", "demandeur", reviewer, NOW)
    assert (verdict.allowed, verdict.code, verdict.on_behalf_of) == expected


def test_policy_options_are_explicit_in_the_definition():
    self_ok = ApprovalStep(id="v", allow_self_approval=True)
    assert authorize(self_ok, SCOPE, "p", "demandeur", person("demandeur", ROLE), NOW).allowed
    no_delegation = ApprovalStep(id="v", allow_delegation=False)
    delegated = person("adjoint", delegation=delegation(), delegator_roles=frozenset({ROLE}))
    assert authorize(no_delegation, SCOPE, "p", "d", delegated, NOW).code == "delegation_not_allowed"
    custom = ApprovalStep(id="v", required_role="daf")
    assert authorize(custom, SCOPE, "p", "d", person("valideur", ROLE), NOW).code == "missing_role"
    with pytest.raises(ValueError):
        Delegation(delegator="a", delegate="a", roles=frozenset({ROLE}), not_before=0, not_after=1)


def test_reason_is_bounded_and_secrets_are_masked():
    cleaned = clean_reason("ok\x00 token=abc123 Bearer eyJhbGciOi " + "A" * 40 + " fin " + "x" * 900)
    assert "abc123" not in cleaned and "eyJhbGciOi" not in cleaned and "A" * 40 not in cleaned
    assert "\x00" not in cleaned and len(cleaned) <= 500 and cleaned.startswith("ok")


# --- moteur : autorisation, audit d'abord ---------------------------------------------

def test_authorized_approval_is_durable_with_all_governance_fields(env):
    engine, audit, _ = env
    run = waiting(engine)
    done = engine.review(SCOPE, run.id, "validation", reviewer=person("valideur", ROLE), approve=True,
                         reason="pièces conformes", correlation_id="req-42")
    assert done.steps["validation"].reviewer == "valideur"
    decision = audit.find(SCOPE.tenant, "workflow.decision", run.id, "validation")
    assert {k: decision[k] for k in ("workflow_id", "workflow_version", "run_id", "requester", "approver",
                                     "decision", "code", "reason", "transition", "correlation_id")} == {
        "workflow_id": "paiement", "workflow_version": 3, "run_id": run.id, "requester": "demandeur",
        "approver": "valideur", "decision": "approved", "code": "authorized", "reason": "pièces conformes",
        "transition": "running", "correlation_id": "req-42"}
    started = audit.find(SCOPE.tenant, "workflow.started", run.id, "")
    assert started["requester"] == "demandeur" and "montant" not in str(started)  # entrées : empreinte seule


@pytest.mark.parametrize("reviewer,code", [
    (person("demandeur", ROLE), "self_approval"),
    (person("valideur", ROLE, tenant="autre-tenant"), "tenant_mismatch"),
    (person("stagiaire"), "missing_role"),
])
def test_forbidden_attempts_are_refused_audited_and_change_nothing(env, reviewer, code):
    engine, audit, _ = env
    run = waiting(engine)
    for approve in (True, False):
        with pytest.raises(WorkflowForbidden) as refused:
            engine.review(SCOPE, run.id, "validation", reviewer=reviewer, approve=approve)
        assert refused.value.code == code
    assert engine.get(SCOPE, run.id).status is RunStatus.WAITING_APPROVAL
    denied = [r for r in audit.history(SCOPE.tenant, run.id) if r["action"] == "workflow.approval_denied"]
    assert [(r["approver"], r["code"], r["attempted"]) for r in denied] == [
        (reviewer.actor, code, "approve"), (reviewer.actor, code, "reject")]
    assert audit.find(SCOPE.tenant, "workflow.decision", run.id, "validation") is None


def test_cross_tenant_scope_never_reaches_the_run(env):
    engine, _, _ = env
    run = waiting(engine)
    other = WorkflowScope(tenant="autre-tenant", app=SCOPE.app)
    with pytest.raises(LookupError):
        engine.review(other, run.id, "validation", reviewer=person("valideur", ROLE, tenant="autre-tenant"),
                      approve=True)


def test_double_approval_is_idempotent_for_the_same_person_and_refused_for_another(env):
    engine, audit, _ = env
    run = waiting(engine)
    first = engine.review(SCOPE, run.id, "validation", reviewer=person("valideur", ROLE), approve=True)
    assert engine.review(SCOPE, run.id, "validation", reviewer=person("valideur", ROLE), approve=True) == first
    with pytest.raises(WorkflowConflict):
        engine.review(SCOPE, run.id, "validation", reviewer=person("second", ROLE), approve=True)
    decisions = [r for r in audit.history(SCOPE.tenant, run.id) if r["action"] == "workflow.decision"]
    assert len(decisions) == 1


def test_concurrent_approvals_produce_exactly_one_durable_decision(env):
    engine, audit, _ = env
    run = waiting(engine)
    barrier = Barrier(4)

    def decide(name):
        barrier.wait(5)
        try:
            return engine.review(SCOPE, run.id, "validation", reviewer=person(name, ROLE), approve=True)
        except (WorkflowBusy, WorkflowConflict) as exc:
            return exc

    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(decide, ["v1", "v2", "v3", "v4"]))
    decisions = [r for r in audit.history(SCOPE.tenant, run.id) if r["action"] == "workflow.decision"]
    assert len(decisions) == 1
    winner = decisions[0]["approver"]
    assert engine.get(SCOPE, run.id).steps["validation"].reviewer == winner
    assert sum(not isinstance(o, Exception) for o in outcomes) >= 1


def test_audit_failure_means_no_approval(env):
    engine, audit, _ = env
    run = waiting(engine)
    audit.fail = True
    with pytest.raises(AuditUnavailable):
        engine.review(SCOPE, run.id, "validation", reviewer=person("valideur", ROLE), approve=True)
    assert engine.get(SCOPE, run.id).status is RunStatus.WAITING_APPROVAL
    audit.fail = False  # la base revient : la même demande aboutit
    assert engine.review(SCOPE, run.id, "validation", reviewer=person("valideur", ROLE),
                         approve=True).status is RunStatus.RUNNING


def test_engine_without_audit_refuses_every_approval(env):
    engine, _, _ = env
    run = waiting(engine)
    bare = WorkflowEngine(engine.queue, allowed_jobs=frozenset(), clock=lambda: NOW)
    with pytest.raises(AuditUnavailable):
        bare.review(SCOPE, run.id, "validation", reviewer=person("valideur", ROLE), approve=True)


def test_interruption_after_durable_write_is_resumed_by_an_idempotent_retry(env, monkeypatch):
    engine, audit, _ = env
    run = waiting(engine)
    save = engine._save

    def lost_lease(*args, **kwargs):  # interruption entre l'audit et l'écriture Valkey
        engine.redis.delete(kwargs["keys"][1])
        return save(*args, **kwargs)

    monkeypatch.setattr(engine, "_save", lost_lease)
    with pytest.raises(WorkflowBusy):
        engine.review(SCOPE, run.id, "validation", reviewer=person("valideur", ROLE), approve=True)
    assert engine.get(SCOPE, run.id).status is RunStatus.WAITING_APPROVAL
    monkeypatch.setattr(engine, "_save", save)
    # Un autre valideur ne peut plus décider : la décision durable l'emporte et est appliquée.
    with pytest.raises(WorkflowConflict):
        engine.review(SCOPE, run.id, "validation", reviewer=person("second", ROLE), approve=False)
    assert engine.get(SCOPE, run.id).steps["validation"].reviewer == "valideur"
    assert engine.review(SCOPE, run.id, "validation", reviewer=person("valideur", ROLE),
                         approve=True).status is RunStatus.RUNNING
    assert len([r for r in audit.history(SCOPE.tenant, run.id) if r["action"] == "workflow.decision"]) == 1


@pytest.mark.parametrize("loss", ["expiry", "restart"])
def test_valkey_loss_keeps_history_and_restores_the_decision(env, loss):
    engine, audit, redis = env
    run = waiting(engine)
    engine.review(SCOPE, run.id, "validation", reviewer=person("valideur", ROLE), approve=True)
    if loss == "expiry":
        redis.delete(engine._run_key(SCOPE, run.id))
    else:
        redis.flushall()  # Valkey redémarré sans persistance : définitions et exécutions perdues
        engine.register(SCOPE, run.definition)
    assert engine.get(SCOPE, run.id) is None
    assert [r["action"] for r in engine.history(SCOPE, run.id)] == ["workflow.started", "workflow.decision"]
    replay = engine.start(SCOPE, "paiement", 3, trigger="event", trigger_key="evt-1",
                          inputs={"montant": "118000"}, requested_by="demandeur")
    assert replay.id == run.id
    restored = engine.advance(SCOPE, run.id)
    assert restored.status is RunStatus.RUNNING and restored.steps["validation"].reviewer == "valideur"
    assert restored.history[-1].kind == "approved_restored"
    with pytest.raises(WorkflowConflict, match="different inputs"):
        engine.start(SCOPE, "paiement", 3, trigger="event", trigger_key="evt-1", inputs={"montant": "1"},
                     requested_by="demandeur")


def test_cancellation_is_durably_audited(env):
    engine, audit, _ = env
    run = waiting(engine)
    engine.cancel(SCOPE, run.id, actor="superviseur", reason="doublon", correlation_id="req-9")
    row = audit.find(SCOPE.tenant, "workflow.cancelled", run.id, "")
    assert (row["actor"], row["requester"], row["transition"], row["correlation_id"]) == (
        "superviseur", "demandeur", "cancelled", "req-9")


# --- relecture #56 : annulation durable, délai d'origine ---------------------------------

def _replay(engine, inputs=None):
    return engine.start(SCOPE, "paiement", 3, trigger="event", trigger_key="evt-1",
                        inputs=inputs or {"montant": "118000"}, requested_by="demandeur")


def test_durably_cancelled_run_is_reborn_cancelled_after_valkey_loss(env):
    engine, audit, redis = env
    run = waiting(engine)
    engine.cancel(SCOPE, run.id, actor="superviseur")
    redis.delete(engine._run_key(SCOPE, run.id))
    reborn = _replay(engine)
    assert reborn.status is RunStatus.CANCELLED
    assert [e.kind for e in reborn.history][-2:] == ["cancelled_restored", "cancelled"]
    assert engine.advance(SCOPE, run.id).status is RunStatus.CANCELLED
    with pytest.raises(WorkflowConflict):  # aucune approbation possible sur une exécution annulée
        engine.review(SCOPE, run.id, "validation", reviewer=person("valideur", ROLE), approve=True)
    assert audit.find(SCOPE.tenant, "workflow.decision", run.id, "validation") is None


def test_cancellation_interrupted_before_valkey_write_blocks_approval(env, monkeypatch):
    engine, _, _ = env
    run = waiting(engine)
    save = engine._save

    def lost_lease(*args, **kwargs):
        engine.redis.delete(kwargs["keys"][1])
        return save(*args, **kwargs)

    monkeypatch.setattr(engine, "_save", lost_lease)
    with pytest.raises(WorkflowBusy):
        engine.cancel(SCOPE, run.id, actor="superviseur")
    monkeypatch.setattr(engine, "_save", save)
    assert engine.get(SCOPE, run.id).status is RunStatus.WAITING_APPROVAL
    # Une approbation tentée avant le prochain cycle ne passe pas : l'annulation durable gagne.
    with pytest.raises(WorkflowConflict, match="durably cancelled"):
        engine.review(SCOPE, run.id, "validation", reviewer=person("valideur", ROLE), approve=True)
    assert engine.get(SCOPE, run.id).status is RunStatus.CANCELLED
    assert engine.audit.find(SCOPE.tenant, "workflow.decision", run.id, "validation") is None


def test_cancellation_interrupted_is_applied_by_advance(env, monkeypatch):
    engine, _, _ = env
    run = waiting(engine)
    save = engine._save

    def lost_lease(*args, **kwargs):
        engine.redis.delete(kwargs["keys"][1])
        return save(*args, **kwargs)

    monkeypatch.setattr(engine, "_save", lost_lease)
    with pytest.raises(WorkflowBusy):
        engine.cancel(SCOPE, run.id, actor="superviseur")
    monkeypatch.setattr(engine, "_save", save)
    restored = engine.advance(SCOPE, run.id)
    assert restored.status is RunStatus.CANCELLED
    assert [e.kind for e in restored.history][-2:] == ["cancelled_restored", "cancelled"]


def test_recreated_run_keeps_its_original_deadline():
    redis = fakeredis.FakeRedis()
    now = [NOW]
    engine = WorkflowEngine(JobQueue(redis, prefix="test:gov:"), allowed_jobs=frozenset(),
                            clock=lambda: now[0], audit=MemoryAudit())
    engine.register(SCOPE, WorkflowDefinition(id="paiement", version=3, timeout_s=60,
                                              steps=(ApprovalStep(id="validation"),)))
    run = _replay(engine)
    redis.delete(engine._run_key(SCOPE, run.id))
    now[0] += 61
    reborn = _replay(engine)
    assert reborn.expires_at == run.expires_at  # pas de délai neuf
    assert engine.advance(SCOPE, run.id).status is RunStatus.FAILED


def test_cancellation_requires_the_audit_trail(env):
    engine, _, _ = env
    run = waiting(engine)
    bare = WorkflowEngine(engine.queue, allowed_jobs=frozenset(), clock=lambda: NOW)
    with pytest.raises(AuditUnavailable):
        bare.cancel(SCOPE, run.id, actor="superviseur")
    assert engine.get(SCOPE, run.id).status is RunStatus.WAITING_APPROVAL
