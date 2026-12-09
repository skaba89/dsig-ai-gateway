"""V31 historique des décisions de qualité contre PostgreSQL réel (RLS, ajout seul).

Rôle applicatif ``dsig_app`` (NOBYPASSRLS). Données synthétiques uniquement.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from threading import Barrier

import pytest
from gateway.quality import (
    APPROVER_ROLE,
    Candidate,
    PostgresQualityHistory,
    QualityConflict,
    decide,
    evaluate,
    get_policy,
)
from gateway.workflows import AuditUnavailable
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

pytestmark = pytest.mark.integration
OWNER_URL = os.getenv("TEST_OWNER_DATABASE_URL")
APP_DIR = Path(__file__).resolve().parents[2] / "app"
if not OWNER_URL:
    pytest.skip("TEST_OWNER_DATABASE_URL absent", allow_module_level=True)

KORA = get_policy("kora-finance.invoice")
ROLES = frozenset({APPROVER_ROLE})
TODAY = date(2026, 12, 9)


def ev(policy, cands, *, subject="doc-1", **kw):
    return evaluate(policy, cands, subject=subject, **kw)


def report(ttc="1 475 000"):
    raw = {"numero": "FAC-Q-1", "date_document": "02/12/2026", "devise": "GNF", "montant_ht": "1 250 000",
           "tva": "225 000", "montant_ttc": ttc}
    subject = "doc:" + hashlib.sha256(ttc.encode()).hexdigest()[:16]  # un sujet par document de test
    return ev(KORA, [Candidate(k, v, 95) for k, v in raw.items()], subject=subject, today=TODAY)


@pytest.fixture(scope="module")
def db():
    env = {**os.environ, "MIGRATION_DATABASE_URL": OWNER_URL}
    for step in (("downgrade", "base"), ("upgrade", "head")):
        subprocess.run([sys.executable, "-m", "alembic", "-c", str(APP_DIR / "alembic.ini"), *step],  # noqa: S603
                       check=True, env=env, cwd=APP_DIR)
    owner = create_engine(OWNER_URL)
    with owner.begin() as c:
        c.execute(text("ALTER ROLE dsig_app LOGIN PASSWORD 'test-app-pw'"))
        for slug in ("qual-a", "qual-b"):
            c.execute(text("INSERT INTO tenants (slug, name) VALUES (:s, :s)"), {"s": slug})
    app = create_engine(make_url(OWNER_URL).set(username="dsig_app", password="test-app-pw"), pool_size=10)
    yield owner, app
    app.dispose()
    owner.dispose()


def test_decision_is_durable_isolated_and_holds_no_document_values(db):
    owner, app = db
    h = PostgresQualityHistory(app)
    r = report()
    d = decide(r, submitted_by="agent-1", reviewer="chef-1", reviewer_roles=ROLES, approve=True)
    stored = h.record("qual-a", d, correlation_id="corr-31")
    assert stored["decision"] == "approved" and stored["digest"] == r.digest
    assert h.record("qual-a", d)["decision"] == "approved"            # rejeu idempotent
    assert len(h.history("qual-a", r.subject)) == 1
    assert h.history("qual-b", r.subject) == []                         # RLS : autre tenant
    with owner.begin() as c:
        row = c.execute(text("SELECT actor, request_id, detail::text FROM audit_log "
                             "WHERE action = 'quality.decision' AND target = :d"), {"d": r.subject}).one()
    assert row[0] == "chef-1" and row[1] == "corr-31"
    assert "1475000" not in row[2] and "FAC-Q-1" not in row[2] and json.loads(row[2])["policy_id"] == KORA.id


def test_contrary_decision_is_refused_and_tenants_are_independent(db):
    _, app = db
    h = PostgresQualityHistory(app)
    r = report("1 475 001")  # rapport bloquant : seul un rejet est possible
    no = decide(r, submitted_by="agent-1", reviewer="chef-1", reviewer_roles=ROLES, approve=False,
                reason="total incohérent")
    h.record("qual-a", no)
    other = decide(r, submitted_by="agent-1", reviewer="chef-2", reviewer_roles=ROLES, approve=False,
                   reason="autre avis")
    with pytest.raises(QualityConflict):
        h.record("qual-a", other)
    assert h.record("qual-b", other)["reviewer"] == "chef-2"


def test_concurrent_decisions_from_several_gateways_leave_exactly_one_row(db):
    owner, _ = db
    r = report("1 475 002")
    n = 6
    barrier = Barrier(n)
    # Une passerelle = un moteur SQLAlchemy distinct (connexions séparées).
    engines = [create_engine(make_url(OWNER_URL).set(username="dsig_app", password="test-app-pw"))
               for _ in range(n)]
    ds = [decide(r, submitted_by="agent", reviewer=f"chef-{i}", reviewer_roles=ROLES, approve=False,
                 reason=f"motif {i}") for i in range(n)]

    def attempt(i):
        barrier.wait()
        try:
            return PostgresQualityHistory(engines[i]).record("qual-a", ds[i])["reviewer"]
        except QualityConflict:
            return None

    try:
        with ThreadPoolExecutor(n) as pool:
            winners = [w for w in pool.map(attempt, range(n)) if w]
    finally:
        for e in engines:
            e.dispose()
    assert len(winners) == 1
    with owner.begin() as c:
        count = c.execute(text("SELECT count(*) FROM audit_log WHERE action = 'quality.decision' "
                               "AND target = :d"), {"d": r.subject}).scalar()
    assert count == 1


def test_history_cannot_be_altered_even_by_owner(db):
    owner, _ = db
    with pytest.raises(DBAPIError), owner.begin() as c:
        c.execute(text("UPDATE audit_log SET detail = '{}'::jsonb WHERE action = 'quality.decision'"))


def test_history_refuses_isolation_levels_where_the_lock_would_not_protect(db):
    _, app = db
    d = decide(report("1 475 003"), submitted_by="a", reviewer="b", reviewer_roles=ROLES, approve=False,
               reason="total faux")
    rr = app.execution_options(isolation_level="REPEATABLE READ")
    with pytest.raises(AuditUnavailable):
        PostgresQualityHistory(rr).record("qual-a", d)
    assert PostgresQualityHistory(app).history("qual-a", d.subject) == []


def test_unknown_tenant_and_database_failure_mean_no_decision(db):
    _, app = db
    d = decide(report(), submitted_by="a", reviewer="b", reviewer_roles=ROLES, approve=True)
    with pytest.raises(AuditUnavailable):
        PostgresQualityHistory(app).record("tenant-inexistant", d)
    dead = create_engine(make_url(OWNER_URL).set(port=1, username="dsig_app", password="x"),
                         connect_args={"connect_timeout": 2})
    with pytest.raises(AuditUnavailable):
        PostgresQualityHistory(dead).record("qual-a", d)
    dead.dispose()


def test_rejection_is_not_bypassed_by_reevaluating_the_same_subject_later(db):
    _, app = db
    h = PostgresQualityHistory(app)
    raw = {"numero": "FAC-Q-9", "date_document": "02/12/2026", "devise": "GNF", "montant_ht": "1 250 000",
           "tva": "225 000", "montant_ttc": "1 475 000"}
    cands = [Candidate(k, v, 95) for k, v in raw.items()]
    day1 = evaluate(KORA, cands, subject="doc:facture-q9", today=TODAY)
    h.record("qual-a", decide(day1, submitted_by="agent", reviewer="chef-1", reviewer_roles=ROLES,
                              approve=False, reason="fournisseur inconnu"))
    day2 = evaluate(KORA, cands, subject="doc:facture-q9", today=date(2026, 12, 10))
    assert day2.digest != day1.digest
    with pytest.raises(QualityConflict):
        h.record("qual-a", decide(day2, submitted_by="agent", reviewer="chef-2", reviewer_roles=ROLES,
                                  approve=True))
    assert [d["decision"] for d in h.history("qual-a", "doc:facture-q9")] == ["rejected"]


def test_same_subject_other_report_conflicts_in_postgres(db):
    _, app = db
    h = PostgresQualityHistory(app)
    base = {"numero": "FAC-Q-7", "date_document": "02/12/2026", "devise": "GNF"}
    one = {**base, "montant_ht": "1 250 000", "tva": "225 000", "montant_ttc": "1 475 000"}
    two = {**base, "montant_ht": "1 000 000", "tva": "180 000", "montant_ttc": "1 180 000"}
    r1 = evaluate(KORA, [Candidate(k, v, 95) for k, v in one.items()], subject="doc:q7", today=TODAY)
    r2 = evaluate(KORA, [Candidate(k, v, 95) for k, v in two.items()], subject="doc:q7", today=TODAY)
    h.record("qual-a", decide(r1, submitted_by="agent", reviewer="chef", reviewer_roles=ROLES, approve=True))
    with pytest.raises(QualityConflict):
        h.record("qual-a", decide(r2, submitted_by="agent", reviewer="chef", reviewer_roles=ROLES, approve=True))
    assert [d["digest"] for d in h.history("qual-a", "doc:q7")] == [r1.digest]
