"""Quality HTTP API against the real Gateway and PostgreSQL dsig_app role."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Thread
from time import monotonic, sleep
from uuid import uuid4

import pytest
import uvicorn
from fastapi.testclient import TestClient
from gateway.auth import digest
from gateway.config import Settings
from gateway.db import tenant_tx
from gateway.main import create_app
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

pytestmark = pytest.mark.integration
OWNER_URL = os.getenv("TEST_OWNER_DATABASE_URL")
APP_DIR = Path(__file__).resolve().parents[2] / "app"
sys.path.insert(0, str(APP_DIR.parent / "sdk" / "python"))
from dsig_gateway import GatewayClient  # noqa: E402

if not OWNER_URL:
    pytest.skip("TEST_OWNER_DATABASE_URL absent", allow_module_level=True)

PATH = "/v1/quality/dossiers"
SUBMIT = "quality:submit"
READ = "quality:read"
DECIDE = "quality:decide"
ACCESS = (
    ("producer", "qual-p01", "kora-finance", "actor-producer", False, [SUBMIT, READ]),
    ("rotated", "qual-p01", "kora-finance", "actor-producer", True, [SUBMIT, READ, DECIDE]),
    ("reviewer", "qual-p01", "kora-finance", "actor-reviewer", True, [READ, DECIDE]),
    ("other-reviewer", "qual-p01", "kora-finance", "actor-other", True, [READ, DECIDE]),
    ("false-reviewer", "qual-p01", "kora-finance", "actor-no-role", False, [READ, DECIDE]),
    ("no-scope", "qual-p01", "kora-finance", "actor-wildcard", True, ["*"]),
    ("unlisted", "qual-p01", "kora-finance", "actor-unlisted", True, [SUBMIT, READ, DECIDE]),
    ("tender", "qual-p01", "guinea-tender-ia", "actor-tender", True, [SUBMIT, READ, DECIDE]),
    ("other-tenant", "qual-p02", "kora-finance", "actor-reviewer", True, [SUBMIT, READ, DECIDE]),
)


def _key(name):
    return f"p01-fixture-{name}-" + "k" * 36


def auth(name):
    return {"Authorization": f"Bearer {_key(name)}"}


def invoice(*, ref=None, ttc="1475000", version=1, review=False):
    values = {"numero": "FAC-SYNTHETIQUE-01", "date_document": datetime.now(UTC).date().isoformat(),
              "devise": "GNF", "montant_ht": "1250000", "tva": "225000", "montant_ttc": ttc}
    return {"reference": ref or uuid4().hex, "version": version, "policy_id": "kora-finance.invoice",
            "candidates": [{"field": k, "raw": v, "confidence": 65 if review and k == "numero" else 95,
                            "origin": "ocr", "page": 1} for k, v in values.items()]}


@pytest.fixture(scope="module")
def quality_db():
    env = {**os.environ, "MIGRATION_DATABASE_URL": OWNER_URL}
    for step in (("downgrade", "base"), ("upgrade", "head")):
        subprocess.run([sys.executable, "-m", "alembic", "-c", str(APP_DIR / "alembic.ini"), *step],
                       check=True, env=env, cwd=APP_DIR)
    owner = create_engine(OWNER_URL)
    with owner.begin() as conn:
        conn.execute(text("ALTER ROLE dsig_app LOGIN PASSWORD 'p01-test-app-pw'"))
        for tenant, apps in (("qual-p01", ("kora-finance", "guinea-tender-ia")), ("qual-p02", ("kora-finance",))):
            tid = conn.execute(text("INSERT INTO tenants (slug, name) VALUES (:s, :s) RETURNING id"),
                               {"s": tenant}).scalar_one()
            for app in apps:
                conn.execute(text("INSERT INTO applications (tenant_id, slug, name) VALUES (:t, :a, :a)"),
                             {"t": tid, "a": app})
    app_url = make_url(OWNER_URL).set(username="dsig_app", password="p01-test-app-pw")
    try:
        yield owner, app_url
    finally:
        owner.dispose()


@pytest.fixture
def configured(quality_db, tmp_path):
    owner, url = quality_db
    keys, actors = tmp_path / "keys.json", tmp_path / "actors.json"
    keys.write_text(json.dumps({"version": 2, "credentials": [
        {"id": key, "tenant": tenant, "app": app, "scopes": scopes, "sha256": digest(_key(key))}
        for key, tenant, app, _, _, scopes in ACCESS
    ]}), encoding="utf-8")
    actors.write_text(json.dumps([
        {"tenant": tenant, "app": app, "credential_id": key, "actor": actor, "approver": role}
        for key, tenant, app, actor, role, _ in ACCESS if key != "unlisted"
    ]), encoding="utf-8")
    return owner, Settings(
        keys_file=keys, quality_api_enabled=True, quality_access_file=actors,
        database_url=url.render_as_string(hide_password=False),
    )


@pytest.fixture
def api(configured):
    _, settings = configured
    app = create_app(settings)
    with TestClient(app) as client:
        yield client
    app.state.db.dispose()


def submit(api, body=None, winner="producer"):
    response = api.post(PATH, headers=auth(winner), json=body or invoice())
    assert response.status_code == 201, response.json()
    return response.json()


def assert_error(response, status, code):
    assert response.status_code == status, response.json()
    assert response.json()["error"]["code"] == code


def test_authorization_and_restricted_fields(api, configured):
    auth_body = invoice()
    assert_error(api.post(PATH, json=auth_body), 401, "unauthorized")
    assert_error(api.post(PATH, headers=auth("no-scope"), json=auth_body), 403, "quality_scope_required")
    assert_error(api.post(PATH, headers=auth("unlisted"), json=auth_body), 403, "quality_access_denied")
    assert_error(api.post(PATH, headers=auth("tender"), json=auth_body), 422, "quality_policy_unavailable")
    assert_error(api.post(PATH, headers=auth("producer"),
                          json={**auth_body, "policy_id": "unknown.policy"}), 422, "quality_policy_unavailable")
    assert_error(api.post(PATH, headers=auth("producer"), json={**auth_body, "actor": "forged"}),
                 422, "validation_error")
    auth_body["candidates"][0]["origin"] = "human"
    assert_error(api.post(PATH, headers=auth("producer"), json=auth_body), 422, "validation_error")
    assert_error(api.post(PATH, headers=auth("producer"), json=invoice(ttc="8" * 60)),
                 422, "quality_candidates_invalid")

    _, settings = configured
    hidden = create_app(replace(settings, quality_api_enabled=False, database_url=None))
    with TestClient(hidden) as tc:
        assert_error(tc.post(PATH, headers=auth("producer"), json=invoice()), 503, "quality_disabled")
    missing = create_app(replace(settings, quality_access_file=None, database_url=None))
    with TestClient(missing) as tc:
        assert_error(tc.post(PATH, headers=auth("producer"), json=invoice()), 503, "quality_access_unavailable")


def test_immutable_version_across_actor_rotation_and_tenants(api):
    request = invoice()
    dossier = submit(api, request)
    identical = api.post(PATH, headers=auth("rotated"), json=request)
    assert identical.status_code == 200 and identical.json() == dossier
    assert dossier["assessment"]["decision"] == "review"
    assert dossier["assessment"]["human_validation_required"]
    assert not {"montant_ttc", "date_document"} & set(dossier["assessment"]["validated_fields"])
    get_path = f"{PATH}/{dossier['id']}"
    assert api.get(get_path, headers=auth("reviewer")).json() == dossier
    for identity in ("tender", "other-tenant"):
        assert_error(api.get(get_path, headers=auth(identity)), 404, "quality_dossier_not_found")
        assert_error(api.get(f"{get_path}/history", headers=auth(identity)), 404, "quality_dossier_not_found")
        assert_error(api.post(f"{get_path}/decision", headers=auth(identity),
                              json={"digest": dossier["digest"], "approve": True}),
                     404, "quality_dossier_not_found")
    assert_error(api.post(PATH, headers=auth("producer"),
                          json=invoice(ref=request["reference"], ttc="1475001")), 409, "quality_version_conflict")
    second = submit(api, invoice(ref=request["reference"], ttc="1475001", version=2))
    assert (second["id"], second["digest"]) != (dossier["id"], dossier["digest"])
    assert second["assessment"]["decision"] == "blocked"
    assert api.get(get_path, headers=auth("reviewer")).json()["is_current"] is False
    assert_error(api.post(f"{get_path}/decision", headers=auth("reviewer"),
                          json={"digest": dossier["digest"], "approve": True}),
                 409, "quality_version_superseded")
    other_tenant = submit(api, request, "other-tenant")
    assert other_tenant["id"] != dossier["id"]


def test_exact_digest_and_server_roles_govern_durable_review(api, configured):
    owner, _ = configured
    dossier = submit(api, invoice(review=True))
    target = f"{PATH}/{dossier['id']}"
    payload = {"digest": dossier["digest"], "approve": True}
    assert dossier["assessment"]["decision"] == "review"
    points = [i["id"] for i in dossier["assessment"]["issues"]]
    assert points
    assert_error(api.post(f"{target}/decision", headers=auth("rotated"), json={**payload, "acknowledged": points}),
                 403, "quality_self_validation")
    assert_error(api.post(f"{target}/decision", headers=auth("false-reviewer"), json=payload),
                 403, "quality_access_denied")
    assert_error(api.post(f"{target}/decision", headers=auth("reviewer"), json={**payload, "reviewer": "forged"}),
                 422, "validation_error")
    assert_error(api.post(f"{target}/decision", headers=auth("reviewer"), json={**payload, "digest": "a" * 64}),
                 409, "quality_digest_mismatch")
    assert_error(api.post(f"{target}/decision", headers=auth("reviewer"), json=payload),
                 422, "quality_unacknowledged")
    full = {**payload, "acknowledged": points, "reason_code": "source_checked"}
    accepted = api.post(f"{target}/decision", headers={**auth("reviewer"), "X-Request-ID": "quality-test-01"},
                        json=full)
    assert accepted.status_code == 200, accepted.json()
    assert accepted.json()["reviewer"] == "actor-reviewer"
    assert accepted.json()["decision"] == "approved"
    assert api.post(f"{target}/decision", headers=auth("reviewer"), json=full).json() == accepted.json()
    assert_error(api.post(f"{target}/decision", headers=auth("other-reviewer"), json=full),
                 409, "quality_decision_conflict")
    assert api.get(f"{target}/history", headers=auth("reviewer")).json() == {
        "dossier": dossier, "decisions": [accepted.json()],
    }
    with owner.begin() as conn:
        result = conn.execute(text("SELECT target, request_id, detail::text FROM audit_log "
                                   "WHERE action = 'quality.decision' AND request_id = 'quality-test-01'")).one()
        assert result.target == f"quality:kora-finance:{dossier['id']}:1"
        assert not any(raw in result[2] for raw in ("1475000", "FAC-SYNTHETIQUE-01"))


def test_ocr_correction_is_bound_to_the_original_and_needs_distinct_review(api):
    source = digest("synthetic-original")
    request = {**invoice(), "document_sha256": source}
    issued = next(candidate for candidate in request["candidates"] if candidate["field"] == "date_document")
    known_date = issued["raw"]
    future_date = (datetime.now(UTC).date() + timedelta(days=720)).isoformat()
    evidence = digest(f"Date : {future_date}")
    issued.update(raw=future_date, method="tesseract", evidence_sha256=evidence)
    initial = submit(api, request)
    assert initial["assessment"]["decision"] == "review"
    assert {point["code"] for point in initial["assessment"]["issues"]} >= {
        "date_out_of_window", "verify_ocr_original",
    }
    corrected = {**request, "version": 2, "previous_digest": initial["digest"], "corrections": [{
        "field": "date_document", "raw": known_date, "page": 1, "evidence_sha256": evidence,
    }]}
    assert_error(api.post(PATH, headers=auth("producer"),
                          json={**corrected, "document_sha256": digest("another-document")}),
                 422, "quality_candidates_invalid")
    current = submit(api, corrected)
    assert current["assessment"]["corrected_fields"] == ["date_document"]
    assert current["assessment"]["previous_digest"] == initial["digest"]
    issue = next(point for point in current["assessment"]["issues"] if point["code"] == "human_correction")
    assert {origin["origin"] for origin in issue["sources"]} == {"ocr", "human"}
    assert {origin["evidence_sha256"] for origin in issue["sources"]} == {evidence}
    payload = {"digest": current["digest"], "approve": True,
               "acknowledged": [point["id"] for point in current["assessment"]["issues"]]}
    target = f"{PATH}/{current['id']}/decision"
    assert_error(api.post(target, headers=auth("rotated"), json=payload), 403, "quality_self_validation")
    approved = api.post(target, headers=auth("reviewer"), json=payload)
    assert approved.status_code == 200 and approved.json()["decision"] == "approved"


def test_approval_of_blocked_dossier_fails_closed_when_audit_is_unavailable(api, configured):
    owner, _ = configured
    dossier = submit(api, invoice(ttc="1475001"))
    target = f"{PATH}/{dossier['id']}"
    payload = {"digest": dossier["digest"], "approve": True}
    assert_error(api.post(f"{target}/decision", headers=auth("reviewer"), json=payload), 422, "quality_blocked")
    assert_error(api.post(f"{target}/decision", headers=auth("reviewer"),
                          json={**payload, "approve": False}), 422, "quality_missing_reason")
    with owner.begin() as conn:
        conn.execute(text("REVOKE INSERT ON audit_log FROM dsig_app"))
    denial = {**payload, "approve": False, "reason_code": "total_mismatch"}
    try:
        assert_error(api.post(f"{target}/decision", headers=auth("reviewer"), json=denial),
                     503, "quality_audit_unavailable")
    finally:
        with owner.begin() as conn:
            conn.execute(text("GRANT INSERT ON audit_log TO dsig_app"))
    assert api.get(f"{target}/history", headers=auth("reviewer")).json()["decisions"] == []
    assert api.post(f"{target}/decision", headers=auth("reviewer"), json=denial).json()["decision"] == "rejected"


def test_real_rls_and_immutable_dsig_app_grants(api, configured, quality_db):
    _, settings = configured
    owner, app_url = quality_db
    dossier = submit(api, invoice(ttc="1475001"))
    app = create_engine(app_url)
    try:
        with owner.begin() as conn:
            tid = conn.execute(text("SELECT id FROM tenants WHERE slug = 'qual-p01'")).scalar_one()
        params = {"id": dossier["id"]}
        with tenant_tx(app, tid) as conn:
            assert conn.execute(text("SELECT count(*) FROM quality_dossiers WHERE id = :id"), params).scalar() == 0
            conn.execute(text("SELECT set_config('app.quality_app', 'guinea-tender-ia', true)"))
            assert conn.execute(text("SELECT count(*) FROM quality_dossiers WHERE id = :id"), params).scalar() == 0
            conn.execute(text("SELECT set_config('app.quality_app', 'kora-finance', true)"))
            record = conn.execute(text("SELECT assessment::text FROM quality_dossiers WHERE id = :id"), params).one()
            assert "sum_mismatch" in record[0]
            assert not any(raw in record[0] for raw in ("1475001", "FAC-SYNTHETIQUE-01"))
            with pytest.raises(DBAPIError, match="permission denied"):
                conn.execute(text("UPDATE quality_dossiers SET version = 100 WHERE id = :id"), params)
    finally:
        app.dispose()
    with owner.begin() as conn, pytest.raises(DBAPIError, match="quality_dossiers is immutable"):
        conn.execute(text("UPDATE quality_dossiers SET version = 100 WHERE id = :id"), params)
    reopened = create_app(settings)
    with TestClient(reopened) as tc:
        assert tc.get(f"{PATH}/{dossier['id']}", headers=auth("reviewer")).json() == dossier
    reopened.state.db.dispose()


def test_concurrent_submission_returns_one_durable_version(api):
    body = invoice()
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(api.post, PATH, headers=auth("producer"), json=body) for _ in range(4)]
    results = [f.result() for f in futures]
    assert sorted(result.status_code for result in results) == [200, 200, 200, 201]
    assert len({result.json()["id"] for result in results}) == 1


def test_review_does_not_reopen_after_the_minimum_audit_retention(api, monkeypatch):
    dossier = submit(api)
    closed_after = datetime.fromisoformat(dossier["submitted_at"]) + timedelta(days=365)

    class ClosedClock:
        @staticmethod
        def now(tz):
            return closed_after.astimezone(tz)

    monkeypatch.setattr("gateway.routers.quality.datetime", ClosedClock)
    target = f"{PATH}/{dossier['id']}"
    assert_error(api.post(f"{target}/decision", headers=auth("reviewer"),
                          json={"digest": dossier["digest"], "approve": True}),
                 410, "quality_review_expired")
    assert api.get(f"{target}/history", headers=auth("reviewer")).json()["decisions"] == []


@contextmanager
def _http_gateway(settings):
    app = create_app(settings)
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=5))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        host, port = listener.getsockname()
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 10
            while not server.started and thread.is_alive() and monotonic() < deadline:
                sleep(0.02)
            assert server.started, "The isolated Gateway did not start"
            yield f"http://{host}:{port}"
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            app.state.db.dispose()
            assert not thread.is_alive(), "The isolated Gateway did not stop"


def test_python_sdk_completes_quality_api_lifecycle(configured):
    _, settings = configured
    with (
        _http_gateway(settings) as url,
        GatewayClient(url, _key("producer"), max_retries=0) as producer,
        GatewayClient(url, _key("reviewer"), max_retries=0) as reviewer,
    ):
        dossier = producer.quality_submit(invoice(), request_id="p01-sdk-submit")
        assert producer.quality_dossier(dossier["id"]) == dossier
        decision = reviewer.quality_decide(dossier["id"], {
            "digest": dossier["digest"], "approve": True,
            "acknowledged": [point["id"] for point in dossier["assessment"]["issues"]],
        })
        assert decision["decision"] == "approved"
        assert reviewer.quality_history(dossier["id"]) == {"dossier": dossier, "decisions": [decision]}
        if os.getenv("DSIG_TEST_TS_QUALITY") == "1":
            subprocess.run(
                ["node", "sdk/typescript/dist/examples/quality-smoke.js"], check=True, timeout=30,
                cwd=APP_DIR.parent, env={**os.environ, "DSIG_QUALITY_URL": url,
                                        "DSIG_QUALITY_PRODUCER_KEY": _key("producer"),
                                        "DSIG_QUALITY_REVIEWER_KEY": _key("reviewer")},
            )


def test_tenant_erasure_purges_all_its_dossier_versions_and_preserves_audit(api, quality_db):
    owner, url = quality_db
    kora = submit(api)
    tender = submit(api, {**invoice(), "policy_id": "guinea-tender.dao"}, winner="tender")
    other_tenant = submit(api, winner="other-tenant")
    target = f"{PATH}/{kora['id']}"
    decided = api.post(f"{target}/decision", headers=auth("reviewer"),
                       json={"digest": kora["digest"], "approve": True,
                             "acknowledged": [point["id"] for point in kora["assessment"]["issues"]]})
    assert decided.status_code == 200

    erase = text("SELECT * FROM tenant_purge_data('qual-p01')")
    application = create_engine(url)
    try:
        with pytest.raises(DBAPIError, match="permission denied"), application.begin() as conn:
            conn.execute(erase)
    finally:
        application.dispose()

    with owner.begin() as conn:
        tid = conn.execute(text("SELECT id FROM tenants WHERE slug = 'qual-p01'")).scalar_one()
        count = conn.execute(text("SELECT count(*) FROM quality_dossiers WHERE tenant_id=:t"), {"t": tid}).scalar_one()
        conn.execute(erase)
        record = conn.execute(text("SELECT detail FROM audit_log WHERE tenant_id=:t AND action='tenant.erase'"),
                              {"t": tid}).scalar_one()
        assert record == {"jobs": 0, "documents": 0, "quality_dossiers": count}
        journal = conn.execute(text("SELECT count(*) FROM audit_log WHERE target=:subject AND action='quality.decision'"),
                               {"subject": f"quality:kora-finance:{kora['id']}:1"}).scalar_one()
        assert journal == 1
    assert count >= 2
    assert api.get(target, headers=auth("reviewer")).status_code == 404
    assert api.get(f"{PATH}/{tender['id']}", headers=auth("tender")).status_code == 404
    assert api.get(f"{PATH}/{other_tenant['id']}", headers=auth("other-tenant")).json() == other_tenant
