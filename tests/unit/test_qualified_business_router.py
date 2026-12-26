"""Qualification and verification policy against the real router/BQE with mocked Ollama."""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import date

import httpx
import pytest
import pytest_asyncio
from gateway.contracts.common import Principal
from gateway.limiter import InferenceLimiter
from gateway.llm import OllamaClient
from gateway.quality.engine import policy_fingerprint
from gateway.quality.policy import FieldRule, QualityPolicy
from gateway.quota import QuotaExceeded, Reservation
from gateway.resources import EngineMemoryProbe
from gateway.router import ModelRouter, ModelSpec
from gateway.router.qualified import (
    BusinessSource,
    BusinessTask,
    EvidenceSelection,
    LinuxResourceProbe,
    ModelApproval,
    QualifiedBusinessRouter,
    ResourceSnapshot,
    RoutingBudget,
    SourceSpan,
    load_approvals,
)

PRIMARY, HEAVY, LARGEST = "gsp-qwen3:1.7b", "qwen3:4b", "qwen3:8b"
DIGESTS = {PRIMARY: "a" * 64, HEAVY: "b" * 64, LARGEST: "c" * 64}
PIPELINE, CORPUS, CONFIG, REPORT = ("1" * 64, "2" * 64, "3" * 64, "4" * 64)
TODAY = date(2026, 12, 20)
PRINCIPAL = Principal(
    credential_id="qualifier", tenant="school-tenant", app="gsp",
    scopes=frozenset({"quality:submit", "chat"}),
)
POLICY = QualityPolicy(
    id="gsp.payment", app="gsp", description="Paiement fictif à vérifier",
    fields=(
        FieldRule(name="student_id", kind="identifier", required=True, pattern=r"^ELEVE-[0-9]{3}$"),
        FieldRule(name="paid_amount", kind="amount", required=True),
        FieldRule(name="currency", kind="currency", required=True),
        FieldRule(name="payment_date", kind="date", required=True),
    ),
    currency_field="currency",
)
SOURCE = BusinessSource("school-tenant", "receipt-42", "Élève ELEVE-987; payé 125000 GNF le 2026-12-19")
CORRECT = {"student_id": "ELEVE-987", "paid_amount": "125000", "currency": "GNF",
           "payment_date": "2026-12-19"}


def literal_reader(source: BusinessSource) -> EvidenceSelection:
    # Trusted role-specific reader in the test. It doesn't inspect the proposal.
    match = re.fullmatch(
        r"Élève (?P<student_id>ELEVE-[0-9]{3}); payé (?P<paid_amount>\d+) "
        r"(?P<currency>[A-Z]+) le (?P<payment_date>[0-9/-]+)", source.text,
    )
    if match is None:
        return EvidenceSelection("CLARIFY")
    return EvidenceSelection("VERIFIED", tuple(SourceSpan(k, *match.span(k)) for k in match.groupdict()))


def task(deterministic=literal_reader, verifier=None) -> BusinessTask:
    return BusinessTask(
        "receipt", POLICY, PIPELINE, CORPUS, "Extraire le reçu en JSON.", deterministic,
        verifier or (lambda source, _proposal: literal_reader(source)),
    )


def approval(model=PRIMARY, **overrides) -> ModelApproval:
    data = dict(
        model=model, task="receipt", manifest_sha256=DIGESTS[model],
        policy_sha256=policy_fingerprint(POLICY), pipeline_sha256=PIPELINE, corpus_sha256=CORPUS,
        configuration_sha256=CONFIG, report_sha256=REPORT, reviewed_by="qualification-ops",
        expires_at_epoch_s=int(time.time()) + 3600, expected=100, executed=100, passed=100,
        critical_errors=0, tenant_violations=0, technical_errors=0,
        peak_memory_mib=1300, cpu_limit_mcores=2000, cold_p99_s=3.0, warm_p95_s=2.0,
    )
    data.update(overrides)
    return ModelApproval(**data)


SNAPSHOT = ResourceSnapshot(CONFIG, 14_000, 7000, 2000, 4096, 4096)


class Backend:
    def __init__(self) -> None:
        self.answers: dict[str, str] = {}
        self.digests = dict(DIGESTS)
        self.calls: list[str] = []
        self.probes = 0
        self.error = False
        self.change_digest = False
        self.pause = 0.0

    async def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            self.probes += 1
            return httpx.Response(200, json={"models": [
                {"name": name, "digest": "sha256:" + digest} for name, digest in self.digests.items()
            ]})
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        if request.url.path == "/api/chat":
            model = json.loads(request.content)["model"]
            self.calls.append(model)
            if self.pause:
                await asyncio.sleep(self.pause)
            if self.error:
                return httpx.Response(500, json={"error": "failed"})
            if self.change_digest:
                self.digests[model] = "d" * 64
            return httpx.Response(200, json={
                "message": {"content": self.answers.get(model, json.dumps(CORRECT))},
                "done": True, "prompt_eval_count": 30, "eval_count": 10,
            })
        return httpx.Response(404)


class Quotas:
    def __init__(self) -> None:
        self.reservations: list[Reservation] = []
        self.denied = False

    @asynccontextmanager
    async def guard(self, principal, kind, estimate_tokens=0):
        if self.denied:
            raise QuotaExceeded("requests_per_day", 60)
        assert principal is PRINCIPAL and kind == "chat" and estimate_tokens > 0
        res = Reservation(kind)
        self.reservations.append(res)
        yield res


@pytest_asyncio.fixture
async def harness():
    backend = Backend()
    client = OllamaClient("http://isolated-ollama:11434", 10, 2048, httpx.MockTransport(backend.handler))
    specs = {m: ModelSpec(m, "ollama", ["chat"], "Apache-2.0", 1200) for m in DIGESTS}
    router = ModelRouter(client, specs, PRIMARY, reserve_mib=3072, headroom=lambda: 14_000)
    limiter = InferenceLimiter(0, 0, 1)
    quotas = Quotas()

    def create(approvals=(), observe=lambda: SNAPSHOT, budget=None):
        return QualifiedBusinessRouter(
            router, limiter, quotas, approvals=approvals, observe=observe, budget=budget,
        )

    yield backend, create, quotas, router, limiter
    await client.aclose()


async def run(router, selected_task=None, source=SOURCE, principal=PRINCIPAL, allow=True):
    return await router.route(
        selected_task or task(lambda _: EvidenceSelection("NEEDS_MODEL")), source,
        principal=principal, today=TODAY, authorize=lambda *_: allow,
    )


@pytest.mark.asyncio
async def test_authoritative_deterministic_first_even_if_no_budget(harness):
    backend, create, quotas, *_ = harness
    result = await run(create(observe=lambda: None), task())
    assert result.status == "VERIFIED" and result.values == CORRECT and result.human_validation_required
    assert result.quality_digest and result.source_sha256 and len(result.spans) == 4
    assert backend.calls == [] and backend.probes == 0 and not quotas.reservations


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["CLARIFY", "REVIEW_REQUIRED", "REJECTED"])
async def test_terminal_uncertainty_never_calls_model(harness, status):
    backend, create, *_ = harness
    result = await run(create((approval(),)), task(lambda _: EvidenceSelection(status)))
    assert result.status == status and result.values is None
    assert backend.probes == 0


@pytest.mark.asyncio
async def test_cross_tenant_and_denied_scope_fail_before_reader(harness):
    backend, create, *_ = harness
    called = []

    def spy(_):
        called.append(True)
        return EvidenceSelection("NEEDS_MODEL")

    r = create((approval(),))
    assert (await run(r, task(spy), source=replace(SOURCE, tenant="other"))).status == "REJECTED"
    assert (await run(r, task(spy), allow=1)).status == "REJECTED"
    assert (await run(r, task(spy), principal=PRINCIPAL.model_copy(update={"scopes": frozenset()}))
            ).status == "REJECTED"
    assert not called and backend.probes == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("change", [
    {"passed": 99}, {"executed": 99}, {"critical_errors": 1}, {"tenant_violations": 1},
    {"technical_errors": 1}, {"expires_at_epoch_s": 1}, {"task": "other"},
    {"manifest_sha256": "0" * 64}, {"policy_sha256": "0" * 64},
    {"pipeline_sha256": "0" * 64}, {"corpus_sha256": "0" * 64},
    {"configuration_sha256": "0" * 64}, {"peak_memory_mib": 4200},
    {"cpu_limit_mcores": 1000}, {"cold_p99_s": 31.0}, {"warm_p95_s": 11.0},
])
async def test_bad_qualification_precludes_model(harness, change):
    backend, create, quotas, *_ = harness
    result = await run(create((approval(**change),)))
    assert result.status == "REVIEW_REQUIRED" and result.values is None and not result.attempts
    assert backend.calls == [] and not quotas.reservations


@pytest.mark.asyncio
async def test_default_no_approvals_no_model(harness):
    backend, create, *_ = harness
    assert (await run(create())).values is None
    assert backend.probes == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("snapshot", [
    None,
    replace(SNAPSHOT, host_free_mib=4000),
    replace(SNAPSHOT, host_cpu_headroom_mcores=2999),
    replace(SNAPSHOT, engine_free_mib=1200),
    replace(SNAPSHOT, engine_memory_limit_mib=8192),
    replace(SNAPSHOT, engine_cpu_limit_mcores=4000),
])
async def test_missing_or_insufficient_budget_blocks(harness, snapshot):
    backend, create, *_ = harness
    assert (await run(create((approval(),), observe=lambda: snapshot))).values is None
    assert backend.calls == []


@pytest.mark.asyncio
async def test_resources_rechecked_after_admission(harness):
    backend, create, *_ = harness
    snapshots = iter([SNAPSHOT, None])
    result = await run(create((approval(),), observe=lambda: next(snapshots)))
    assert result.values is None and backend.calls == []


@pytest.mark.asyncio
async def test_source_verified_fallback_returns_review_only_and_charges(harness):
    backend, create, quotas, *_ = harness
    backend.answers[PRIMARY] = json.dumps({**CORRECT, "paid_amount": "999"})
    result = await run(create((approval(PRIMARY), approval(HEAVY))))
    assert result.status == "REVIEW_REQUIRED" and result.reason == "model_proposal_independently_verified"
    assert result.values == CORRECT and result.human_validation_required and result.quality_digest
    direct = await run(create(), task())
    assert result.quality_digest != direct.quality_digest
    assert result.approved_model_digest == DIGESTS[HEAVY] and result.approval_report_sha256 == REPORT
    assert result.attempts == (PRIMARY, HEAVY) and backend.calls == [PRIMARY, HEAVY]
    assert [r.tokens for r in quotas.reservations] == [40, 40]
    assert all(r.charge_on_failure for r in quotas.reservations)


@pytest.mark.asyncio
async def test_at_most_two_attempts_and_no_hallucination(harness):
    backend, create, *_ = harness
    backend.answers[PRIMARY] = '{"paid_amount":"1","paid_amount":"2"}'
    backend.answers[HEAVY] = json.dumps({**CORRECT, "paid_amount": "750500"})
    result = await run(create(tuple(approval(m) for m in DIGESTS)))
    assert result.status == "REVIEW_REQUIRED" and result.values is None
    assert backend.calls == [PRIMARY, HEAVY]


@pytest.mark.asyncio
async def test_unqualified_fallback_never_called(harness):
    backend, create, *_ = harness
    backend.answers[PRIMARY] = json.dumps({**CORRECT, "currency": "EUR"})
    assert (await run(create((approval(),)))).values is None
    assert backend.calls == [PRIMARY]


@pytest.mark.asyncio
async def test_model_tag_changes_during_call_rejected(harness):
    backend, create, *_ = harness
    backend.change_digest = True
    result = await run(create((approval(), approval(HEAVY))))
    assert result.status == "REJECTED" and result.reason == "model_identity_changed" and result.values is None
    assert backend.calls == [PRIMARY]


@pytest.mark.asyncio
async def test_unavailable_model_no_fallback_with_uncertain_work(harness):
    backend, create, quotas, *_ = harness
    backend.error = True
    router = create((approval(), approval(HEAVY)))
    result = await run(router)
    assert result.status == "REVIEW_REQUIRED" and result.values is None
    assert result.attempts == (PRIMARY,) and backend.calls == [PRIMARY]
    assert quotas.reservations[0].tokens > 0 and quotas.reservations[0].charge_on_failure
    backend.error = False
    assert (await run(router)).reason == "engine_reconciliation_required"
    assert backend.calls == [PRIMARY]


@pytest.mark.asyncio
async def test_hard_deadline_applies_to_real_async_inference(harness):
    backend, create, _, _, limiter = harness
    backend.pause = 0.2
    result = await run(create(
        (approval(cold_p99_s=0.005), approval(HEAVY, cold_p99_s=0.005)),
        budget=RoutingBudget(total_timeout_s=0.05),
    ))
    assert result.reason == "inference_unavailable" and not limiter.busy
    assert backend.calls == [PRIMARY]


@pytest.mark.asyncio
async def test_existing_limiter_and_quota_reject_before_model(harness):
    backend, create, quotas, _, limiter = harness
    r = create((approval(),))
    async with limiter.slot("other"):
        assert (await run(r)).reason == "admission_unavailable"
    quotas.denied = True
    assert (await run(r)).reason == "admission_unavailable"
    assert backend.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("source", [
    replace(SOURCE, text=SOURCE.text.replace("GNF", "FCFA")),
    replace(SOURCE, text=SOURCE.text.replace("2026-12-19", "05/04/2026")),
])
async def test_legacy_bqe_ambiguity_is_not_laundered(harness, source):
    _, create, *_ = harness
    result = await run(create(), task(), source)
    assert result.status == "CLARIFY" and result.values is None


@pytest.mark.asyncio
async def test_bqe_blocks_invalid_identifier_and_unproven_model_values(harness):
    backend, create, *_ = harness

    def fabricated(_source, _proposal):
        return EvidenceSelection("VERIFIED", (SourceSpan("student_id", 0, 4),))

    r = create((approval(), approval(HEAVY)))
    result = await run(r, task(lambda _: EvidenceSelection("NEEDS_MODEL"), fabricated))
    assert result.reason == "bqe_not_ready" and result.values is None and backend.calls == [PRIMARY]


@pytest.mark.asyncio
async def test_no_model_on_missing_or_overlapping_provenance(harness):
    backend, create, *_ = harness
    invalid = task(lambda _: EvidenceSelection("VERIFIED", (SourceSpan("student_id", 5, 800),)))
    assert (await run(create(), invalid)).reason == "invalid_provenance"
    overlap = task(lambda _: EvidenceSelection("VERIFIED", (
        SourceSpan("student_id", 6, 15), SourceSpan("paid_amount", 6, 15),
    )))
    assert (await run(create(), overlap)).reason == "overlapping_roles"
    assert backend.probes == 0


def test_operator_manifest_requires_strict_schema_and_evidence_hash(tmp_path):
    path = tmp_path / "approvals.json"
    evidence = b'{"test":"qualification fixture"}'
    digest = hashlib.sha256(evidence).hexdigest()
    report = tmp_path / f"{digest}.json"
    good = approval(report_sha256=digest)
    report.write_bytes(evidence)
    path.write_text(json.dumps([good.model_dump()]))
    assert load_approvals(path, evidence_dir=tmp_path) == (good,)
    report.write_bytes(b"{}")
    with pytest.raises(ValueError, match="digest mismatch"):
        load_approvals(path, evidence_dir=tmp_path)
    report.write_bytes(evidence)
    path.write_text(json.dumps([{**good.model_dump(), "critical_errors": False}]))
    with pytest.raises(ValueError):
        load_approvals(path, evidence_dir=tmp_path)
    path.write_text(json.dumps([{**good.model_dump(), "unknown": "metadata"}]))
    with pytest.raises(ValueError):
        load_approvals(path, evidence_dir=tmp_path)


def test_linux_resource_probe_fails_closed_and_respects_parent_ceiling(tmp_path, monkeypatch):
    root, group = tmp_path / "cgroups", tmp_path / "cgroups" / "ollama"
    group.mkdir(parents=True)
    (root / "cgroup.controllers").write_text("cpu memory")
    for folder, quota in ((root, "200000 100000"), (group, "400000 100000")):
        (folder / "cpu.max").write_text(quota)
        (folder / "memory.max").write_text(str(4 * 1024**3))
        (folder / "memory.current").write_text(str(512 * 1024**2))
    monkeypatch.setattr("gateway.router.qualified.host_headroom_mib", lambda: 10_000)
    monkeypatch.setattr("gateway.router.qualified.os.cpu_count", lambda: 8)
    monkeypatch.setattr("gateway.router.qualified.os.getloadavg", lambda: (1.0, 1.0, 1.0))
    probe = LinuxResourceProbe(EngineMemoryProbe(root, group.relative_to(root)), CONFIG)
    result = probe()
    assert result is not None
    assert result.engine_cpu_limit_mcores == 2000 and result.engine_free_mib == 3584
    assert result.host_cpu_headroom_mcores == 7000
    (group / "cpu.max").unlink()
    assert probe() is None


@pytest.mark.asyncio
async def test_valid_json_injection_cannot_create_business_facts(harness):
    backend, create, *_ = harness
    backend.answers[PRIMARY] = json.dumps({**CORRECT, "approved": "true", "tenant": "other"})
    backend.answers[HEAVY] = json.dumps({**CORRECT, "student_id": "125000"})
    output = await run(create((approval(), approval(HEAVY))))
    assert output.values is None and output.human_validation_required
    assert backend.calls == [PRIMARY, HEAVY]


@pytest.mark.asyncio
async def test_unicode_cfa_alias_does_not_get_legacy_default(harness):
    backend, create, *_ = harness
    source = replace(SOURCE, text=SOURCE.text.replace("GNF", "ＦＣＦＡ"))

    def selected(src):
        start = src.text.index("ＦＣＦＡ")
        return EvidenceSelection("VERIFIED", (SourceSpan("currency", start, start + 4),))

    output = await run(create(), task(selected), source)
    assert output.status == "CLARIFY" and output.values is None and backend.calls == []


@pytest.mark.asyncio
async def test_disabled_existing_registry_model_cannot_be_approved(harness):
    backend, create, _, router, _ = harness
    router.specs[PRIMARY].enabled = False
    assert (await run(create((approval(),)))).values is None
    assert backend.probes == 0


@pytest.mark.asyncio
async def test_cancelled_inference_does_not_reopen_unknown_server_work(harness):
    backend, create, _, _, limiter = harness
    backend.pause = 1.0
    router = create((approval(), approval(HEAVY)))
    request = asyncio.create_task(run(router))
    async with asyncio.timeout(1):
        while not backend.calls:
            await asyncio.sleep(0)
    request.cancel()
    with pytest.raises(asyncio.CancelledError):
        await request
    assert not limiter.busy
    assert (await run(router)).reason == "engine_reconciliation_required"
    assert backend.calls == [PRIMARY]


def test_linux_resource_probe_rejects_unavailable_cpu_telemetry(tmp_path, monkeypatch):
    root, group = tmp_path / "cgroups", tmp_path / "cgroups" / "ollama"
    group.mkdir(parents=True)
    (root / "cgroup.controllers").write_text("cpu memory")
    for folder in (root, group):
        (folder / "cpu.max").write_text("200000 100000")
        (folder / "memory.max").write_text(str(4 * 1024**3))
        (folder / "memory.current").write_text(str(512 * 1024**2))
    monkeypatch.setattr("gateway.router.qualified.host_headroom_mib", lambda: 10_000)
    monkeypatch.setattr("gateway.router.qualified.os.cpu_count", lambda: 8)
    probe = LinuxResourceProbe(EngineMemoryProbe(root, group.relative_to(root)), CONFIG)
    # A true cgroup root may omit cpu.max; a nested root must expose it.
    (root / "cgroup.type").write_text("domain")
    (root / "cpu.max").unlink()
    assert probe() is None
