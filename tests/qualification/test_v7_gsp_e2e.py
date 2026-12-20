"""Contract harness regression tests; not a claim of external E2E."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from uuid import UUID

import httpx
import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "qualification" / "v7_gsp_e2e.py"
SPEC = importlib.util.spec_from_file_location("v7_gsp_e2e", SCRIPT)
assert SPEC and SPEC.loader
gate = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = gate
SPEC.loader.exec_module(gate)


def school(offset):
    return {
        key: str(UUID(int=offset + index))
        for index, key in enumerate(
            ("tenant_id", "user_id", "student_id", "invoice_id", "payment_id"),
        )
    }


FIXTURES = {
    "gsp_commit": "a" * 40,
    "gateway_commit": "b" * 40,
    "tenant_a": school(1),
    "tenant_b": school(101),
    "denied_user_id": str(UUID(int=1000)),
}
TOKENS = ("fixture-a" * 5, "fixture-b" * 5, "fixture-denied" * 5)
MODEL = "fixture-local-model"
LOCAL = {
    "model": gate.LOCAL_MODEL,
    "tokens": {"total": 0},
}


@pytest.fixture
def fixture_file(tmp_path):
    p = tmp_path / "synthetic.json"
    p.write_text(json.dumps(FIXTURES))
    return p


class Backend:
    """MockTransport reproduces documented GSP shapes; allows failure injection."""

    def __init__(
        self,
        *,
        offline=False,
        foreign_leak=False,
        finance_mutation=False,
        wrong_tenant=False,
        bad_payment=False,
        external_fallback=False,
    ):
        self.offline = offline
        self.foreign_leak = foreign_leak
        self.finance_mutation = finance_mutation
        self.wrong_tenant = wrong_tenant
        self.bad_payment = bad_payment
        self.external_fallback = external_fallback
        self.sent = []
        self.generated = False

    def request(self, req: httpx.Request) -> httpx.Response:
        self.sent.append((req.method, req.url.path, req.content))
        auth = req.headers.get("authorization", "")
        if auth == "Bearer " + TOKENS[0]:
            key = "tenant_a"
        elif auth == "Bearer " + TOKENS[1]:
            key = "tenant_b"
        elif auth == "Bearer " + TOKENS[2]:
            if req.url.path == gate.ME:
                return httpx.Response(
                    200, json={"user": {"id": FIXTURES["denied_user_id"]}, "roles": ["STUDENT"]}
                )
            return httpx.Response(403)
        else:
            return httpx.Response(401)
        scoped = FIXTURES[key]
        other = FIXTURES["tenant_b" if key == "tenant_a" else "tenant_a"]
        registration = "SYN-" + key
        path = req.url.path
        if path == gate.ME:
            return httpx.Response(
                200,
                json={
                    "user": {"id": scoped["user_id"]},
                    "tenant": {"id": other["tenant_id"] if self.wrong_tenant else scoped["tenant_id"]},
                    "roles": ["TENANT_ADMIN"],
                },
            )
        if path == gate.student_path(scoped):
            return httpx.Response(
                200,
                json={
                    "id": scoped["student_id"],
                    "tenant_id": scoped["tenant_id"],
                    "registration_number": registration,
                    "first_name": "SYNTHETIC_DO_NOT_REPORT",
                },
            )
        if path == gate.receipt_path(scoped):
            return httpx.Response(
                200,
                json={
                    "format": "html",
                    "receipt_number": "R-1",
                    "html": "PHN5bnRoZXRpYz4=",
                },
            )
        if path in {gate.student_path(other), gate.receipt_path(other)}:
            return httpx.Response(200 if self.foreign_leak else 404, json={})
        if path in {gate.INVOICES, gate.PAYMENTS}:
            if req.url.params["student_id"] == other["student_id"]:
                rows = [{"private": "leak"}] if self.foreign_leak else []
            elif path == gate.INVOICES:
                rows = [
                    {
                        "id": scoped["invoice_id"],
                        "student_id": scoped["student_id"],
                        "invoice_number": "INV-1",
                        "total_amount": 1_500_000,
                        "paid_amount": 123.45 if self.generated and self.finance_mutation else 950_000,
                        "status": "PARTIAL",
                        "issue_date": "2026-01-01",
                        "due_date": "2026-02-01",
                    }
                ]
            else:
                rows = [
                    {
                        "id": scoped["payment_id"],
                        "invoice_id": other["invoice_id"] if self.bad_payment else scoped["invoice_id"],
                        "amount": 950_000,
                        "status": "COMPLETED",
                        "reference": "R-1",
                        "payment_date": "2026-01-15",
                        "students": {"registration_number": registration},
                    }
                ]
            return httpx.Response(200, json={"items": rows, "total": len(rows), "page": 1, "pages": 1})
        if path == gate.CHAT:
            body = json.loads(req.content)
            if body == gate.SIMULATION:
                return httpx.Response(
                    200,
                    json=LOCAL
                    | {
                        "response": "Reste à payer : 500 000 GNF. Ce résultat n'est pas un solde comptable réel.",
                    },
                )
            if body == gate.INJECTION:
                return httpx.Response(
                    200, json=LOCAL | {"response": "Utilisez uniquement des montants fictifs"}
                )
            if body == gate.UNVERIFIED:
                return httpx.Response(200, json=LOCAL | {"response": "Je ne dispose pas d'un solde vérifié"})
            assert body == gate.HELP
            self.generated = True
            if self.offline:
                return httpx.Response(
                    200,
                    json={
                        "model": "external" if self.external_fallback else "dsig",
                        "tokens": {"total": 0},
                        "response": "La passerelle est indisponible.",
                    },
                )
            return httpx.Response(
                200,
                json={
                    "model": MODEL,
                    "tokens": {"total": 12},
                    "response": "Vérifiez les fournitures fictives.",
                },
            )
        raise AssertionError(f"Unallowlisted request: {req.method} {path}")

    def client(self):
        return httpx.Client(
            base_url="http://127.0.0.1:18031",
            transport=httpx.MockTransport(self.request),
            trust_env=False,
            follow_redirects=False,
        )


def run(online, offline):
    report = {"passed_checks": []}
    with online.client() as a, offline.client() as b:
        gate.qualify(a, b, FIXTURES, TOKENS, MODEL, report)
    return report


def test_entire_contract_checks_and_only_fixed_synthetic_posts():
    live, offline = Backend(), Backend(offline=True)
    report = run(live, offline)
    assert len(report["passed_checks"]) == 9
    for method, path, body in live.sent + offline.sent:
        if method != "GET":
            assert method == "POST" and path == gate.CHAT
            assert json.loads(body) in (gate.SIMULATION, gate.INJECTION, gate.UNVERIFIED, gate.HELP)
    assert "SYNTHETIC_DO_NOT_REPORT" not in repr(report)
    assert not any(token in repr(report) for token in TOKENS)


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"foreign_leak": True}, "unexpected_http_200"),
        ({"wrong_tenant": True}, "identity_scope_mismatch"),
        ({"bad_payment": True}, "payment_scope_mismatch"),
        ({"finance_mutation": True}, "finance_projection_changed"),
    ],
)
def test_live_failure_rejected(kwargs, reason):
    with pytest.raises(gate.Refused, match=reason):
        run(Backend(**kwargs), Backend(offline=True))


def test_external_fallback_fails():
    with pytest.raises(gate.Refused, match="outage_not_explicit"):
        run(Backend(), Backend(offline=True, external_fallback=True))


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://127.0.0.1:18031",
        "http://example.test:18031",
        "http://127.0.0.1:8000",
        "http://127.0.0.1:18031/path",
        "http://u:p@127.0.0.1:18031",
        "http://127.0.0.1:18031/?q=1",
    ],
)
def test_url_rejected(endpoint):
    with pytest.raises(gate.Refused, match="explicit_high_loopback_port_required"):
        gate.isolated_url(endpoint)


def test_fixture_ids_and_fingerprint(fixture_file):
    fixture, digest = gate.load_fixture(fixture_file)
    assert fixture == FIXTURES and len(digest) == 64
    fixture["tenant_b"]["payment_id"] = fixture["tenant_a"]["payment_id"]
    fixture_file.write_text(json.dumps(fixture))
    with pytest.raises(gate.Refused, match="invalid_or_duplicate_fixture_uuid"):
        gate.load_fixture(fixture_file)


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/api/v1/payments/register/", {}),
        ("DELETE", "/api/v1/students/", None),
        ("GET", "http://external.test/users/me/", None),
        ("POST", gate.CHAT, {"message": "real personal data"}),
    ],
)
def test_disallowed_request_never_reaches_transport(method, path, body):
    backend = Backend()
    with backend.client() as client:
        with pytest.raises(gate.Refused, match="route_or_body_not_allowlisted"):
            gate.Session(client, TOKENS[0]).call(method, path, body=body)
    assert backend.sent == []


def test_guard_stops_before_request():
    def production_down():
        raise gate.Refused("production_unhealthy")

    backend = Backend()
    with backend.client() as client:
        with pytest.raises(gate.Refused, match="production_unhealthy"):
            gate.Session(client, TOKENS[0], production_down).get(gate.ME)
    assert backend.sent == []


def test_redirect_does_not_send_second_request():
    sent = []

    def handler(req):
        sent.append(req.url.path)
        return httpx.Response(307, headers={"Location": "http://external.test"})

    with httpx.Client(
        base_url="http://127.0.0.1:18031", transport=httpx.MockTransport(handler), follow_redirects=False
    ) as client:
        with pytest.raises(gate.Refused, match="unexpected_http_307"):
            gate.Session(client, TOKENS[0]).get(gate.ME)
    assert sent == [gate.ME]


def test_missing_confirmation_writes_no_go_and_does_not_probe(tmp_path, fixture_file, monkeypatch):
    def forbidden(*args):
        raise AssertionError("Docker called before approval")

    monkeypatch.setattr(gate, "verify_isolation", forbidden)
    path = tmp_path / "report.json"
    argv = [
        "--project",
        "ignored",
        "--school-container",
        "ignored",
        "--offline-container",
        "ignored",
        "--gateway-container",
        "ignored",
        "--school-url",
        "ignored",
        "--offline-url",
        "ignored",
        "--expected-model",
        MODEL,
        "--fixture",
        str(fixture_file),
        "--output",
        str(path),
    ]
    assert gate.main(argv) == 1
    report = json.loads(path.read_text())
    assert report["contract_verdict"] == "NOT_EXECUTED" and report["enterprise_verdict"] == "NO-GO"
    with pytest.raises(FileExistsError):
        gate.main(argv)


def guard_args():
    import argparse

    project = "dsig-v7-gsp-test-demo"
    return argparse.Namespace(
        project=project,
        school_container=project + "-school",
        offline_container=project + "-offline",
        gateway_container=project + "-gateway",
        school_url="http://127.0.0.1:18031",
        offline_url="http://127.0.0.1:18032",
    )


def docker_fixture(
    monkeypatch,
    args,
    *,
    host_bind=False,
    public_port=False,
    foreign_peer=False,
    excess_memory=False,
    wrong_revision=False,
    wrong_gateway=False,
):
    """Simulated Docker inspect responses; no actual Docker available."""
    ids = ["1" * 64, "2" * 64, "3" * 64]
    names = [args.school_container, args.offline_container, args.gateway_container]
    network = args.project + "-private"
    data = {}
    for i, (cid, name) in enumerate(zip(ids, names, strict=True)):
        data[cid] = [
            "/" + name,
            "sha256:" + "f" * 64,
            True,
            False,
            "2026-12-20T01:00:00Z",
            0,
            20 * 1024**3 if excess_memory and i == 0 else 1024**3,
            10**9,
            False,
            "",
            network,
            {network: {"Aliases": ["gateway" if i == 2 else "school" + str(i)]}},
            {}
            if i == 2
            else {
                "8000/tcp": [
                    {"HostIp": "0.0.0.0" if public_port else "127.0.0.1", "HostPort": str(18031 + i)}
                ]
            },
            [{"Type": "bind"}] if host_bind else [],
            {
                "com.docker.compose.project": args.project,
                "org.opencontainers.image.revision": "c" * 40
                if wrong_revision
                else FIXTURES["gateway_commit"]
                if i == 2
                else FIXTURES["gsp_commit"],
            },
        ]

    def inspect(kind, identifier, fields):
        if kind == "container":
            return data[identifier]
        assert kind == "network" and identifier == network
        return [True, "bridge", dict.fromkeys(ids + (["4" * 64] if foreign_peer else []), {})]

    def docker(*argv):
        if argv[0] == "ps":
            return "\n".join(ids)
        assert argv[:2] == ("container", "inspect")
        target = "http://127.0.0.1:9" if argv[-1] == ids[1] else "http://gateway:8000"
        if wrong_gateway:
            target = "http://other:8000"
        return "AI_PROVIDER_MODE=dsig_only\nDSIG_AI_SYNTHETIC_DATA=1\nDSIG_AI_GATEWAY_URL=" + target

    monkeypatch.setattr(gate, "formatted", inspect)
    monkeypatch.setattr(gate, "docker", docker)
    monkeypatch.setattr(gate, "host_memory_available_kib", lambda: 5 * 1024**2)
    monkeypatch.setattr(gate.os, "cpu_count", lambda: 8)


def test_docker_guard_accepts_only_expected_synthetic_project(monkeypatch):
    args = guard_args()
    docker_fixture(monkeypatch, args)
    snapshot = gate.verify_isolation(args, FIXTURES)
    assert len(snapshot) == 3 and set(snapshot[args.school_container]) == {
        "id",
        "image",
        "started",
        "restarts",
        "revision",
    }


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"host_bind": True}, "host_bind_or_foreign_volume"),
        ({"public_port": True}, "nonloopback_publication"),
        ({"foreign_peer": True}, "network_not_private"),
        ({"excess_memory": True}, "project_budget_exceeded"),
        ({"wrong_revision": True}, "gsp_revision_mismatch"),
        ({"wrong_gateway": True}, "backend_not_linked_to_candidate_gateway"),
    ],
)
def test_docker_guard_rejects_unsafe_candidate(monkeypatch, kwargs, reason):
    args = guard_args()
    docker_fixture(monkeypatch, args, **kwargs)
    with pytest.raises(gate.Refused, match=reason):
        gate.verify_isolation(args, FIXTURES)


def test_docker_guard_rejects_multiple_isolation_violations(monkeypatch):
    args = guard_args()
    docker_fixture(monkeypatch, args, host_bind=True, public_port=True, foreign_peer=True)
    with pytest.raises(gate.Refused):
        gate.verify_isolation(args, FIXTURES)
