"""Opt-in FINAL99 V7.2 business routing; no implicit change to chat/RAG.

Only trusted application code constructs policies, authorization, source readers,
resource probes and reviewed model approvals. No HTTP request may supply these.
A model is a proposal generator, not the source of a business fact.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from ..contracts.common import Principal
from ..limiter import InferenceLimiter, Rejected
from ..llm import ModelUnavailable
from ..quality.engine import Candidate, QualityReport, evaluate, policy_fingerprint
from ..quality.policy import QualityPolicy
from ..quality.values import normalize_currency
from ..quota import QuotaBackend, QuotaExceeded
from ..quotas import QuotaUnavailable
from ..resources import EngineMemoryProbe
from . import ModelRouter, NoRoute, host_headroom_mib

Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Status = Literal["VERIFIED", "REVIEW_REQUIRED", "CLARIFY", "REJECTED"]
ReaderStatus = Literal["VERIFIED", "REVIEW_REQUIRED", "CLARIFY", "REJECTED", "NEEDS_MODEL"]
MODEL_ORDER = ("gsp-qwen3:1.7b", "qwen3:4b", "qwen3:8b")
SUPPORTED_MODELS = frozenset((*MODEL_ORDER, "qwen3:0.6b", "qwen3:1.7b"))


class ModelApproval(BaseModel):
    """Task-specific operator-reviewed evidence, NOT an automatic benchmark verdict."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    model: str
    task: str
    manifest_sha256: Digest
    policy_sha256: Digest
    pipeline_sha256: Digest
    corpus_sha256: Digest
    configuration_sha256: Digest
    report_sha256: Digest
    reviewed_by: str = Field(min_length=1, max_length=128)
    expires_at_epoch_s: int = Field(gt=0)
    expected: int = Field(ge=100)
    executed: int = Field(ge=0)
    passed: int = Field(ge=0)
    critical_errors: int = Field(ge=0)
    tenant_violations: int = Field(ge=0)
    technical_errors: int = Field(ge=0)
    peak_memory_mib: int = Field(gt=0)
    cpu_limit_mcores: int = Field(gt=0)
    cold_p99_s: float = Field(gt=0, allow_inf_nan=False)
    warm_p95_s: float = Field(gt=0, allow_inf_nan=False)

    def accurate(self) -> bool:
        return (
            self.expected == self.executed == self.passed
            and self.critical_errors == self.tenant_violations == self.technical_errors == 0
            and bool(self.reviewed_by.strip())
        )


def load_approvals(path: Path, *, evidence_dir: Path) -> tuple[ModelApproval, ...]:
    """Load a trusted read-only manifest and check content-addressed qualification reports.

    This proves the referenced evidence has not changed, not that an untrusted
    author is entitled to approve a model. Keep the manifest operator-controlled.
    """
    approvals = TypeAdapter(tuple[ModelApproval, ...]).validate_json(path.read_bytes())
    for digest in {approval.report_sha256 for approval in approvals}:
        report = evidence_dir / f"{digest}.json"
        with report.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != digest:
            raise ValueError("qualification report digest mismatch")
    return approvals


class RoutingBudget(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    max_attempts: int = Field(default=2, ge=1, le=2)
    total_timeout_s: float = Field(default=30.0, gt=0, le=120, allow_inf_nan=False)
    max_warm_p95_s: float = Field(default=10.0, gt=0, allow_inf_nan=False)
    max_engine_cpu_mcores: int = Field(default=2000, gt=0)
    max_engine_memory_mib: int = Field(default=4096, gt=0)
    reserve_host_mib: int = Field(default=3072, ge=3072)
    reserve_host_cpu_mcores: int = Field(default=1000, ge=1000)
    context_tokens: int = Field(default=2048, gt=0)
    output_tokens: int = Field(default=256, ge=1, le=512)


@dataclass(frozen=True)
class ResourceSnapshot:
    # Must represent the actual running image and settings, not merely a desired configuration.
    configuration_sha256: str
    host_free_mib: int
    host_cpu_headroom_mcores: int
    engine_cpu_limit_mcores: int
    engine_memory_limit_mib: int
    engine_free_mib: int


@dataclass(frozen=True)
class LinuxResourceProbe:
    """Read-only cgroup v2 ceilings and host headroom. Unknown/unlimited fails closed.

    The caller pins and verifies the configuration fingerprint externally (image,
    engine settings, prompt/token budgets). CPU headroom is a conservative load
    average admission signal, not a reservation. The cgroup ceiling is the hard
    CPU limit; all callers must share the same inference limiter.
    """

    engine: EngineMemoryProbe
    configuration_sha256: str

    def __call__(self) -> ResourceSnapshot | None:
        try:
            memory = self.engine()
            free = host_headroom_mib()
            root = self.engine.root.resolve(strict=True)
            group = (root / self.engine.relative_group).resolve(strict=True)
            if root not in group.parents:
                return None
            ceilings: list[int] = []
            for scope in (group, *group.parents):
                path = scope / "cpu.max"
                if (not path.exists() and scope == root and (root / "cgroup.controllers").is_file()
                        and not (root / "cgroup.type").exists()):
                    break  # top-level cgroup has no per-group CPU quota
                quota, period = path.read_text(encoding="ascii").split()
                denominator = int(period)
                if denominator <= 0:
                    return None
                if quota != "max":
                    numerator = int(quota)
                    if numerator <= 0:
                        return None
                    ceilings.append(numerator * 1000 // denominator)
                if scope == root:
                    break
            host_cpus = os.cpu_count()
            if (memory is None or memory.limit_mib is None or memory.available_mib is None
                    or free is None or not host_cpus or not ceilings):
                return None
            cpuset = group / "cpuset.cpus.effective"
            if cpuset.exists():
                last = -1
                count = 0
                for item in cpuset.read_text(encoding="ascii").strip().split(","):
                    if not re.fullmatch(r"[0-9]+(?:-[0-9]+)?", item):
                        return None
                    first, _, end = item.partition("-")
                    low, high = int(first), int(end or first)
                    if low <= last or high < low:
                        return None
                    count += high - low + 1
                    last = high
                ceilings.append(count * 1000)
            headroom = max(0, int((host_cpus - os.getloadavg()[0]) * 1000))
            return ResourceSnapshot(
                self.configuration_sha256, free, headroom, min(ceilings),
                memory.limit_mib, memory.available_mib,
            )
        except (OSError, RuntimeError, ValueError, OverflowError):
            return None


@dataclass(frozen=True)
class BusinessSource:
    """Source loaded by an authorized backend, not a self-asserted tenant claim."""

    tenant: str
    subject: str
    text: str


@dataclass(frozen=True)
class SourceSpan:
    field: str
    start: int
    end: int


@dataclass(frozen=True)
class EvidenceSelection:
    status: ReaderStatus
    spans: tuple[SourceSpan, ...] = ()


@dataclass(frozen=True)
class BusinessTask:
    name: str
    policy: QualityPolicy
    pipeline_sha256: str    # current verifier / extractor code and policy dependencies
    corpus_sha256: str      # frozen, approved independent corpus
    prompt: str            # trusted application instructions; never user-supplied
    deterministic: Callable[[BusinessSource], EvidenceSelection]
    # MUST independently verify semantic role, scope, validity and absence of ambiguity.
    # Matching a substring proposed by the model is not independent verification.
    verify: Callable[[BusinessSource, Mapping[str, str]], EvidenceSelection]
    model_order: tuple[str, ...] = MODEL_ORDER  # explicit opt-in via reviewed approvals


@dataclass(frozen=True)
class BusinessResult:
    status: Status
    reason: str
    values: dict[str, str] | None = None
    spans: tuple[SourceSpan, ...] = ()
    source_sha256: str | None = None
    quality_digest: str | None = None
    attempts: tuple[str, ...] = ()
    human_validation_required: Literal[True] = True
    approved_model_digest: str | None = None
    approval_report_sha256: str | None = None


def _result_from_spans(
    task: BusinessTask, source: BusinessSource, selection: EvidenceSelection, today: date,
) -> BusinessResult:
    """Run the existing Business Quality Engine over independently selected literal spans."""
    if selection.status in ("REJECTED", "CLARIFY", "REVIEW_REQUIRED"):
        return BusinessResult(selection.status, "independent_reader")
    if selection.status != "VERIFIED" or not selection.spans or len(selection.spans) > 200:
        return BusinessResult("REVIEW_REQUIRED", "unverified_source")
    candidates: list[Candidate] = []
    accepted: list[SourceSpan] = []
    for span in selection.spans:
        rule = task.policy.rule(span.field)
        if (rule is None or type(span.start) is not int or type(span.end) is not int
                or not 0 <= span.start < span.end <= len(source.text)
                or span.end - span.start > 128):
            return BusinessResult("REJECTED", "invalid_provenance")
        if any(other.field != span.field and span.start < other.end and other.start < span.end
               for other in accepted):
            return BusinessResult("CLARIFY", "overlapping_roles")
        raw = source.text[span.start:span.end]
        # Legacy BQE accepts CFA=XOF. Do not silently inherit this assumption.
        # Amount spans may contain numbers only; the currency has its own proof.
        if rule.kind == "currency":
            literal = re.sub(r"[.\s]", "", unicodedata.normalize("NFKD", raw).upper())
            normalized = normalize_currency(raw)
            if ((normalized == "XOF" and literal != "XOF")
                    or (normalized == "USD" and literal not in {"USD", "US$"})
                    or literal == "CFN"):
                return BusinessResult("CLARIFY", "ambiguous_currency")
        if rule.kind == "amount" and not re.fullmatch(r"[0-9.,'\s]+", raw):
            return BusinessResult("CLARIFY", "amount_requires_literal_number")
        match = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-]\d{4}", raw.strip())
        if rule.kind == "date" and match and (
            int(match[1]) <= 12 and int(match[2]) <= 12 and match[1] != match[2]
        ):
            return BusinessResult("CLARIFY", "ambiguous_numeric_date")
        candidates.append(Candidate(span.field, raw, 100, origin="rule", evidence=raw))
        accepted.append(span)
    report: QualityReport = evaluate(task.policy, candidates, subject=source.subject, today=today)
    required = {field.name for field in task.policy.fields if field.required}
    if report.decision != "ready" or report.issues or not required <= report.values.keys():
        return BusinessResult("REVIEW_REQUIRED", "bqe_not_ready")
    return BusinessResult(
        "VERIFIED", "source_and_bqe_verified", dict(report.values), tuple(accepted),
        hashlib.sha256(source.text.encode()).hexdigest(), report.digest,
    )


def _review_model_proposal(
    task: BusinessTask, source: BusinessSource, verified: BusinessResult,
    proposal: Mapping[str, str], today: date, approval: ModelApproval, attempts: tuple[str, ...],
) -> BusinessResult:
    # Preserve model origin in BQE's own digest; a model confirmation never
    # becomes a rule/human candidate simply because it agrees with the source.
    candidates = [
        Candidate(span.field, source.text[span.start:span.end], 100,
                  origin="rule", evidence=source.text[span.start:span.end])
        for span in verified.spans
    ]
    candidates.extend(Candidate(field, raw, 100, origin="llm") for field, raw in proposal.items())
    report = evaluate(task.policy, candidates, subject=source.subject, today=today)
    if (report.decision != "review" or report.values != verified.values
            or not report.issues or any(issue.code != "llm_estimate" for issue in report.issues)):
        return BusinessResult("REVIEW_REQUIRED", "bqe_model_review_failed", attempts=attempts)
    return BusinessResult(
        "REVIEW_REQUIRED", "model_proposal_independently_verified",
        dict(report.values), verified.spans, verified.source_sha256, report.digest, attempts,
        approved_model_digest=approval.manifest_sha256, approval_report_sha256=approval.report_sha256,
    )

def _parse_proposal(text: str) -> dict[str, str] | None:
    if not isinstance(text, str) or len(text) > 32_768:
        return None

    def pairs(items: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    try:
        value = json.loads(text, object_pairs_hook=pairs)
    except (ValueError, RecursionError):
        return None
    if not isinstance(value, dict) or not value or not all(type(v) is str for v in value.values()):
        return None
    return value


class QualifiedBusinessRouter:
    def __init__(
        self, router: ModelRouter, limiter: InferenceLimiter, quotas: QuotaBackend,
        *, approvals: tuple[ModelApproval, ...] = (),
        observe: Callable[[], ResourceSnapshot | None], budget: RoutingBudget | None = None,
    ) -> None:
        self.router, self.limiter, self.quotas = router, limiter, quotas
        self.approvals, self.observe = tuple(approvals), observe
        self.budget = budget or RoutingBudget()
        self._uncertain_completion = False
        keys = {(approval.task, approval.model) for approval in self.approvals}
        if len(keys) != len(self.approvals):
            raise ValueError("duplicate model approval")

    def _eligible(
        self, task: BusinessTask, model: str, snapshot: ResourceSnapshot, remaining: float,
    ) -> ModelApproval | None:
        spec = self.router.specs.get(model)
        if model not in SUPPORTED_MODELS or spec is None or not spec.enabled or "chat" not in spec.tasks:
            return None
        b = self.budget
        approval = next((a for a in self.approvals if a.task == task.name and a.model == model), None)
        if (approval is None or not approval.accurate() or approval.expires_at_epoch_s <= time.time()
                or approval.policy_sha256 != policy_fingerprint(task.policy)
                or approval.pipeline_sha256 != task.pipeline_sha256
                or approval.corpus_sha256 != task.corpus_sha256
                or approval.configuration_sha256 != snapshot.configuration_sha256
                or approval.cold_p99_s > remaining or approval.warm_p95_s > b.max_warm_p95_s
                or snapshot.engine_cpu_limit_mcores != approval.cpu_limit_mcores
                or not 0 < snapshot.engine_cpu_limit_mcores <= b.max_engine_cpu_mcores
                or snapshot.host_cpu_headroom_mcores < b.reserve_host_cpu_mcores
                + snapshot.engine_cpu_limit_mcores
                or not 0 < snapshot.engine_memory_limit_mib <= b.max_engine_memory_mib):
            return None
        # Conservatively reserve the entire measured peak even on a reported warm model.
        memory = max(spec.memory_mib, approval.peak_memory_mib)
        if (memory > snapshot.engine_memory_limit_mib or memory > snapshot.engine_free_mib
                or snapshot.host_free_mib < memory + b.reserve_host_mib):
            return None
        return approval

    async def route(
        self, task: BusinessTask, source: BusinessSource, *, principal: Principal, today: date,
        authorize: Callable[[Principal, BusinessSource, BusinessTask], bool],
    ) -> BusinessResult:
        """Authorize first; deterministic answers make no model probe or call.

        A fully returned but incorrect proposal may trigger one qualified fallback.
        Timeout/transport failure stops: Ollama might still be processing the first
        request, so do not overlap it with another. No raw text is returned/logged.
        """
        attempts: list[str] = []
        try:
            if (principal.tenant != source.tenant or "quality:submit" not in principal.scopes
                    or authorize(principal, source, task) is not True):
                return BusinessResult("REJECTED", "access_denied")
        except Exception:
            return BusinessResult("REJECTED", "access_denied")
        if not isinstance(source.text, str) or not source.text or len(source.text) > 16_384:
            return BusinessResult("CLARIFY", "source_size")
        try:
            selection = task.deterministic(source)
            if selection.status != "NEEDS_MODEL":
                return _result_from_spans(task, source, selection, today)
        except Exception:
            return BusinessResult("REVIEW_REQUIRED", "deterministic_reader_failed")
        # A local rule that detected ambiguity, invalid data, or partial evidence
        # cannot request fallback to make the answer look more certain.
        if selection.spans or "chat" not in principal.scopes:
            return BusinessResult("REVIEW_REQUIRED", "fallback_not_authorized")

        budget = self.budget
        # Byte length is deliberately conservative for UTF-8 tokenization plus template overhead.
        estimate = len(source.text.encode()) + len(task.prompt.encode()) + 64 + budget.output_tokens
        if estimate > min(budget.context_tokens, self.router.ollama.context_tokens):
            return BusinessResult("REVIEW_REQUIRED", "context_budget")
        loop = asyncio.get_running_loop()
        deadline = loop.time() + budget.total_timeout_s
        selected = tuple(dict.fromkeys(task.model_order))
        try:
            async with asyncio.timeout_at(deadline):
                async with self.limiter.slot(
                    principal.credential_id, application=f"{principal.tenant}/{principal.app}",
                ):
                    if self._uncertain_completion:
                        return BusinessResult("REVIEW_REQUIRED", "engine_reconciliation_required")
                    for model in selected:
                        if len(attempts) >= budget.max_attempts:
                            break
                        snapshot = self.observe()
                        if snapshot is None:
                            break
                        approval = self._eligible(task, model, snapshot, deadline - loop.time())
                        if approval is None:
                            continue
                        before = await self.router.ollama.installed_model_digests()
                        if before.get(model) != approval.manifest_sha256:
                            continue
                        # Every attempt holds the shared inference slot and separately reserves quota.
                        async with self.quotas.guard(principal, "chat", estimate_tokens=estimate) as res:
                            current = self.observe()
                            fresh = (
                                self._eligible(task, model, current, deadline - loop.time())
                                if current is not None else None
                            )
                            if fresh != approval:
                                res.tokens, res.units = 0, 0
                                continue
                            attempts.append(model)
                            res.tokens = estimate
                            res.charge_on_failure = True  # unknown/partial work must not be free
                            res.meta["model"] = model
                            # Keep this opt-in router quarantined after uncertain cancellation,
                            # until a trusted operator checks the engine and recreates the router.
                            self._uncertain_completion = True
                            try:
                                routed, completion = await self.router.complete(
                                    "chat", [{"role": "system", "content": task.prompt},
                                             {"role": "user", "content": source.text}],
                                    budget.output_tokens, requested=model,
                                )
                            except NoRoute:
                                self._uncertain_completion = False
                                res.tokens, res.units = 0, 0
                                continue
                            self._uncertain_completion = False
                            counts = (completion.prompt_tokens, completion.completion_tokens)
                            if all(type(count) is int and count >= 0 for count in counts):
                                res.tokens = sum(counts)
                        after = await self.router.ollama.installed_model_digests()
                        if routed != model or after.get(model) != approval.manifest_sha256:
                            self._uncertain_completion = True
                            return BusinessResult(
                                "REJECTED", "model_identity_changed", attempts=tuple(attempts),
                            )
                        proposal = _parse_proposal(completion.text)
                        if proposal is None or not proposal.keys() <= {r.name for r in task.policy.fields}:
                            continue
                        verified = _result_from_spans(
                            task, source, task.verify(source, MappingProxyType(proposal)), today,
                        )
                        if verified.status != "VERIFIED":
                            return BusinessResult(verified.status, verified.reason, attempts=tuple(attempts))
                        if proposal != verified.values:
                            continue  # never accept different values, even with valid JSON
                        # A model-assisted suggestion remains subject to human review. Only
                        # independently verified values and evidence leave this boundary.
                        return _review_model_proposal(
                            task, source, verified, proposal, today, approval, tuple(attempts),
                        )
        except (Rejected, QuotaExceeded, QuotaUnavailable):
            return BusinessResult("REVIEW_REQUIRED", "admission_unavailable", attempts=tuple(attempts))
        except (TimeoutError, ModelUnavailable):
            return BusinessResult("REVIEW_REQUIRED", "inference_unavailable", attempts=tuple(attempts))
        except Exception:
            return BusinessResult("REVIEW_REQUIRED", "qualification_unavailable", attempts=tuple(attempts))
        return BusinessResult("REVIEW_REQUIRED", "no_qualified_verified_result", attempts=tuple(attempts))
