"""Moteur de qualité métier mutualisé (V31).

Entrée : des valeurs candidates (lues par règle, OCR, modèle ou corrigées par un
humain), chacune avec sa confiance et sa source. Sortie : un rapport qui dit,
champ par champ, ce qui est certain, ce qui manque, ce qui est ambigu et
pourquoi, puis une décision : ``blocked`` (aucune approbation possible),
``review`` (approbation possible après prise en compte explicite de chaque
point) ou ``ready`` (prêt pour la validation humaine, qui reste obligatoire).

Les calculs (sommes, dates, devises) sont déterministes, en ``Decimal``. Une
valeur estimée par un modèle n'est jamais présentée comme certaine.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from .policy import (
    DateOrderCheck,
    DateWindowCheck,
    FieldRule,
    PositiveCheck,
    QualityPolicy,
    SumCheck,
)
from .values import MINOR_UNITS, Amount, Problem, normalize_currency, parse_amount, parse_date

Origin = Literal["rule", "ocr", "llm", "human"]
Decision = Literal["blocked", "review", "ready"]
MAX_EVIDENCE = 160
MAX_CANDIDATES = 200
_CERTAIN_KINDS = frozenset({"amount", "date", "currency"})


@dataclass(frozen=True)
class Candidate:
    field: str
    raw: str
    confidence: int
    origin: Origin = "rule"
    page: int | None = None
    evidence: str = ""

    def __post_init__(self) -> None:
        if not 0 <= self.confidence <= 100:
            raise ValueError("confiance hors de 0..100")
        if self.origin not in ("rule", "ocr", "llm", "human"):
            raise ValueError("origine inconnue")


@dataclass(frozen=True)
class Source:
    origin: Origin
    page: int | None
    evidence: str


@dataclass(frozen=True)
class Issue:
    code: str
    severity: Literal["block", "review"]
    field: str | None
    message: str
    sources: tuple[Source, ...] = ()


@dataclass(frozen=True)
class QualityReport:
    policy_id: str
    app: str
    decision: Decision
    # Valeurs certaines seulement, normalisées : date ISO, montant décimal aux
    # décimales de la devise, code ISO 4217, texte tel que lu.
    values: dict[str, str]
    issues: tuple[Issue, ...]
    checks_passed: tuple[str, ...]
    checks_skipped: tuple[str, ...]
    ignored_fields: tuple[str, ...]
    evaluated_on: date
    digest: str
    human_validation_required: bool = True

    @property
    def blocking(self) -> tuple[Issue, ...]:
        return tuple(i for i in self.issues if i.severity == "block")

    @property
    def to_review(self) -> tuple[Issue, ...]:
        return tuple(i for i in self.issues if i.severity == "review")


@dataclass
class _State:
    policy: QualityPolicy
    today: date
    issues: list[Issue] = field(default_factory=list)
    values: dict[str, object] = field(default_factory=dict)

    def add(self, code: str, severity: str, rule: FieldRule | None, message: str,
            cands: Iterable[Candidate] = ()) -> None:
        sources = tuple(Source(c.origin, c.page, c.evidence[:MAX_EVIDENCE]) for c in cands)
        self.issues.append(Issue(code, severity, rule.name if rule else None, message, sources))  # type: ignore[arg-type]


def _parse(rule: FieldRule, raw: str, currency: str | None) -> object | Problem:
    if rule.kind == "amount":
        return parse_amount(raw, currency)
    if rule.kind == "date":
        return parse_date(raw)
    if rule.kind == "currency":
        return normalize_currency(raw)
    text = " ".join(raw.split())
    if not text:
        return Problem("missing_value", "valeur vide")
    return text if rule.kind == "text" else text.upper()


def _severity_for(rule: FieldRule) -> str:
    return "block" if rule.required or rule.kind in _CERTAIN_KINDS else "review"


def _field(state: _State, rule: FieldRule, cands: list[Candidate], currency: str | None) -> None:
    if not cands:
        if rule.required:
            state.add("missing_field", "block", rule, f"« {rule.name} » est exigé et n'a pas été trouvé.")
        return
    human = [c for c in cands if c.origin == "human"]
    if human:
        cands = human  # une correction humaine remplace les lectures automatiques
    parsed: list[tuple[Candidate, object]] = []
    for cand in cands:
        value = _parse(rule, cand.raw, currency)
        if isinstance(value, Problem):
            sev = "block" if value.code.startswith("ambiguous") else _severity_for(rule)
            state.add(value.code, sev, rule, f"« {rule.name} » : {value.detail}.", [cand])
            continue
        if isinstance(value, Amount):
            value = value.value
        parsed.append((cand, value))
    if len(parsed) != len(cands):
        return  # une lecture au moins est douteuse : aucune valeur n'est retenue
    distinct = {_canonical(v) for _, v in parsed}
    if len(distinct) > 1:
        state.add("conflicting_values", "block", rule,
                  f"« {rule.name} » : {len(distinct)} valeurs différentes trouvées ; une seule est attendue.",
                  cands)
        return
    value = parsed[0][1]
    llm = [c for c in cands if c.origin == "llm"]
    if llm:
        if rule.kind in _CERTAIN_KINDS or rule.required:
            state.add("llm_estimate", "block", rule,
                      f"« {rule.name} » n'a été proposé que par un modèle : une estimation n'est pas une "
                      "valeur métier ; à saisir ou confirmer par une personne.", llm)
            return
        state.add("llm_estimate", "review", rule,
                  f"« {rule.name} » a été proposé par un modèle : à relire.", llm)
    best = max(c.confidence for c in cands)
    if best < rule.min_confidence and not human:
        state.add("low_confidence", "review", rule,
                  f"« {rule.name} » lu avec une confiance de {best} (seuil {rule.min_confidence}).", cands)
    if rule.kind == "currency" and value not in state.policy.allowed_currencies:
        state.add("currency_not_allowed", "block", rule,
                  f"La devise {value} n'est pas acceptée par cette application.", cands)
        return
    if rule.kind == "identifier" and rule.pattern:
        if not re.fullmatch(rule.pattern, str(value)):
            state.add("invalid_identifier", _severity_for(rule), rule,
                      f"« {rule.name} » ne respecte pas le format attendu.", cands)
            return
    state.values[rule.name] = value


def _canonical(value: object) -> str:
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _checks(state: _State) -> tuple[list[str], list[str]]:
    passed: list[str] = []
    skipped: list[str] = []
    for check in state.policy.checks:
        if isinstance(check, SumCheck):
            names = (check.total, *check.parts)
        elif isinstance(check, DateOrderCheck):
            names = (check.before, check.after)
        else:
            names = (check.field,)
        label = f"{check.type}:{'/'.join(names)}"
        if not all(n in state.values for n in names):
            # Opérande absent : si un champ facultatif n'a pas été fourni, le contrôle
            # ne s'applique pas ; sinon son défaut est déjà signalé et bloque.
            skipped.append(label)
            continue
        v = state.values
        rule = state.policy.rule(names[0])
        if isinstance(check, SumCheck):
            parts = sum((v[p] for p in check.parts), Decimal(0))  # type: ignore[misc]
            ok = v[check.total] == parts
            msg = (f"« {check.total} » ({_canonical(v[check.total])}) ≠ "
                   f"{' + '.join(check.parts)} ({_canonical(parts)}).")
            code = "sum_mismatch"
        elif isinstance(check, PositiveCheck):
            ok = v[check.field] > 0  # type: ignore[operator]
            msg, code = f"« {check.field} » doit être strictement positif.", "nonpositive_amount"
        elif isinstance(check, DateOrderCheck):
            ok = v[check.before] <= v[check.after]  # type: ignore[operator]
            msg = f"« {check.before} » ({_canonical(v[check.before])}) est postérieure à « {check.after} » " \
                  f"({_canonical(v[check.after])})."
            code = "date_order"
        elif isinstance(check, DateWindowCheck):
            d = v[check.field]
            past, future = check.max_past_days, check.max_future_days
            low = state.today - timedelta(days=past) if past is not None else None
            high = state.today + timedelta(days=future) if future is not None else None
            ok = (low is None or d >= low) and (high is None or d <= high)  # type: ignore[operator]
            msg = (f"« {check.field} » ({_canonical(d)}) est hors de la période admise "
                   f"au {state.today.isoformat()}.")
            code = "date_out_of_window"
        else:  # pragma: no cover - union fermée, validée par la politique
            raise TypeError(f"contrôle inconnu : {check.type}")
        if ok:
            passed.append(label)
        else:
            state.add(code, check.severity, rule, msg)
    return passed, skipped


def _normalized(state: _State, currency: str | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, value in state.values.items():
        if isinstance(value, Decimal) and currency in MINOR_UNITS:
            value = value.quantize(Decimal(1).scaleb(-MINOR_UNITS[currency]))
        out[name] = _canonical(value) if not isinstance(value, Decimal) else format(value, "f")
    return out


def _digest(policy: QualityPolicy, cands: Sequence[Candidate], today: date) -> str:
    body = {"policy": policy.id, "today": today.isoformat(),
            "candidates": sorted([c.field, c.raw, c.origin, c.confidence, c.page] for c in cands)}
    blob = json.dumps(body, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


def evaluate(policy: QualityPolicy, candidates: Sequence[Candidate], *, today: date,
             upstream_reasons: Sequence[str] = ()) -> QualityReport:
    """Évalue ``candidates`` selon ``policy`` au jour ``today`` (fourni : rejouable)."""
    if len(candidates) > MAX_CANDIDATES:
        raise ValueError("trop de valeurs candidates")
    state = _State(policy, today)
    by_field: dict[str, list[Candidate]] = {}
    for cand in candidates:
        by_field.setdefault(cand.field, []).append(cand)
    declared = {r.name for r in policy.fields}
    ignored = tuple(sorted(set(by_field) - declared))
    currency: str | None = None
    order = sorted(policy.fields, key=lambda r: r.kind != "currency")  # la devise d'abord
    for rule in order:
        _field(state, rule, by_field.get(rule.name, []), currency)
        if rule.name == policy.currency_field:
            currency = state.values.get(rule.name)  # type: ignore[assignment]
    if policy.currency_field and currency is None and any(
            r.kind == "amount" and r.name in by_field for r in policy.fields):
        state.add("amount_without_currency", "block", policy.rule(policy.currency_field),
                  "Des montants sont présents mais la devise n'est pas établie : ils ne peuvent pas être "
                  "interprétés avec certitude.")
    for reason in upstream_reasons:
        state.add("upstream_review", "review", None, f"Extraction : {reason[:200]}")
    passed, skipped = _checks(state)
    decision: Decision = ("blocked" if any(i.severity == "block" for i in state.issues)
                          else "review" if state.issues else "ready")
    return QualityReport(
        policy_id=policy.id, app=policy.app, decision=decision, values=_normalized(state, currency),
        issues=tuple(state.issues), checks_passed=tuple(passed), checks_skipped=tuple(skipped),
        ignored_fields=ignored, evaluated_on=today, digest=_digest(policy, candidates, today))


def from_analysis(analysis) -> tuple[list[Candidate], list[str]]:
    """Convertit une ``DocumentAnalysis`` V23 en candidats (origine ``rule``) et motifs amont."""
    cands = [Candidate(f.name, f.value, f.confidence, "rule", f.page, f.evidence) for f in analysis.fields]
    return cands, list(analysis.review_reasons)
