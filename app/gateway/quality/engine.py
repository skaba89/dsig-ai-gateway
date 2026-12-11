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
from dataclasses import asdict, dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from ..contracts.documents import DocumentAnalysis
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
MAX_TEXT = 200
# En dessous, une lecture automatique d'un montant, d'une date ou d'une devise est
# bloquante (pas seulement à relire) : seule une saisie humaine peut la remplacer.
BLOCK_BELOW_CONFIDENCE = 50
MAX_CANDIDATES = 200
_CERTAIN_KINDS = frozenset({"amount", "date", "currency"})
_OCR_METHODS = frozenset({"tesseract", "tesseract_line_autocontrast", "tesseract_numeric_word", "paddleocr"})


@dataclass(frozen=True)
class Candidate:
    field: str
    raw: str
    confidence: int
    origin: Origin = "rule"
    page: int | None = None
    evidence: str = ""
    method: str | None = None
    evidence_sha256: str | None = None

    def __post_init__(self) -> None:
        if not 0 <= self.confidence <= 100:
            raise ValueError("confiance hors de 0..100")
        if self.origin not in ("rule", "ocr", "llm", "human"):
            raise ValueError("origine inconnue")
        if self.method in _OCR_METHODS and self.origin != "ocr":
            raise ValueError("une lecture OCR doit garder son origine")


@dataclass(frozen=True)
class Source:
    origin: Origin
    page: int | None
    evidence: str
    confidence: int | None = None
    method: str | None = None
    evidence_sha256: str | None = None


@dataclass(frozen=True)
class Issue:
    # Identifiant stable du point (« code:champ », suffixé « #n » s'il se répète) : la
    # prise en compte humaine se fait point par point, jamais par code.
    id: str
    code: str
    severity: Literal["block", "review"]
    field: str | None
    message: str
    sources: tuple[Source, ...] = ()


@dataclass(frozen=True)
class QualityReport:
    # Ce qui est évalué (document, dossier et sa version) : clé des décisions.
    subject: str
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
    # Champs dont la valeur vient d'une saisie humaine (noms seulement).
    corrected_fields: tuple[str, ...]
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
    corrected: list[str] = field(default_factory=list)
    unverified: set[str] = field(default_factory=set)

    def add(self, code: str, severity: str, rule: FieldRule | None, message: str,
            cands: Iterable[Candidate] = ()) -> None:
        sources = tuple(Source(c.origin, c.page, c.evidence[:MAX_EVIDENCE], c.confidence, c.method,
                               c.evidence_sha256) for c in cands)
        name = rule.name if rule else None
        base = f"{code}:{name or 'document'}"
        n = sum(1 for i in self.issues if i.id == base or i.id.startswith(base + "#"))
        self.issues.append(Issue(base if n == 0 else f"{base}#{n + 1}", code, severity,  # type: ignore[arg-type]
                                 name, message, sources))


_NUMERIC_DATE = re.compile(r"\s*(\d{1,2})[/.\-](\d{1,2})[/.\-]\d{4}\s*")
# Devises dont les documents peuvent suivre la convention mois/jour.
_MONTH_FIRST_CURRENCIES = frozenset({"USD"})


def _parse(rule: FieldRule, raw: str, currency: str | None) -> object | Problem:
    if rule.kind == "amount":
        return parse_amount(raw, currency)
    if rule.kind == "date":
        m = _NUMERIC_DATE.fullmatch(raw)
        if (m and currency in _MONTH_FIRST_CURRENCIES and m[1] != m[2]
                and int(m[1]) <= 12 and int(m[2]) <= 12):
            return Problem("ambiguous_date", "jour et mois interchangeables (convention JJ/MM ou MM/JJ)")
        return parse_date(raw)
    if rule.kind == "currency":
        return normalize_currency(raw)
    text = " ".join(raw.split())
    if not text:
        return Problem("missing_value", "valeur vide")
    if len(text) > MAX_TEXT:
        return Problem("invalid_value", "valeur trop longue")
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
        # Une valeur saisie à la main remplace les lectures automatiques, mais n'efface
        # pas le doute : le validateur doit la voir et la prendre en compte explicitement
        # (sinon le demandeur pourrait transformer une estimation en valeur « certaine »).
        replaced = [c for c in cands if c.origin != "human"]
        state.add("human_correction", "review", rule,
                  f"« {rule.name} » a été saisi ou corrigé à la main"
                  + (f", en remplacement de {len(replaced)} lecture(s) automatique(s)" if replaced else "")
                  + " : à vérifier sur le document source.", [*replaced, *human])
        state.corrected.append(rule.name)
        cands = human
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
        confirmed = len(llm) < len(cands)  # une lecture déterministe donne la même valeur
        if not confirmed and (rule.kind in _CERTAIN_KINDS or rule.required):
            state.add("llm_estimate", "block", rule,
                      f"« {rule.name} » n'a été proposé que par un modèle : une estimation n'est pas une "
                      "valeur métier ; à saisir ou confirmer par une personne.", llm)
            return
        state.add("llm_estimate", "review", rule,
                  f"« {rule.name} » a été proposé par un modèle"
                  + (" et confirmé par une lecture déterministe" if confirmed else "") + " : à relire.",
                  cands)
    best = max(c.confidence for c in cands)
    if best < BLOCK_BELOW_CONFIDENCE and not human and rule.kind in _CERTAIN_KINDS:
        state.add("very_low_confidence", "block", rule,
                  f"« {rule.name} » lu avec une confiance de {best} : trop faible pour un montant, une date "
                  "ou une devise ; à saisir par une personne.", cands)
        return
    if best < rule.min_confidence and not human:
        state.add("low_confidence", "review", rule,
                  f"« {rule.name} » lu avec une confiance de {best} (seuil {rule.min_confidence}).", cands)
    ocr = [cand for cand in cands if cand.origin == "ocr"]
    if ocr and rule.kind in {"date", "amount"}:
        state.add("verify_ocr_original", "review", rule,
                  f"« {rule.name} » provient d'un scan et doit être vérifié sur l'original.", ocr)
        state.unverified.add(rule.name)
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
        if name in state.unverified:
            continue
        out[name] = _canonical(value) if not isinstance(value, Decimal) else format(value, "f")
    return out


SUBJECT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/#-]{0,127}")


def policy_fingerprint(policy: QualityPolicy) -> str:
    """Empreinte du CONTENU de la politique (seuils, contrôles, gravités), pas seulement de son id.

    Canonique : identique d'un processus à l'autre. ``model_dump_json`` sérialise un
    ``frozenset`` dans l'ordre de hachage (``PYTHONHASHSEED``) : les ensembles sont triés.
    """
    data = policy.model_dump(mode="json")
    data["allowed_currencies"] = sorted(data["allowed_currencies"])
    blob = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()


def _candidate_key(candidate: Candidate) -> str:
    # La page est un entier ou null. Le même ordre sert à l’évaluation et au condensat.
    return json.dumps([candidate.field, candidate.raw, candidate.origin, candidate.confidence,
                       candidate.page, candidate.evidence[:MAX_EVIDENCE], candidate.method,
                       candidate.evidence_sha256], ensure_ascii=False)


def _digest(policy: QualityPolicy, cands: Sequence[Candidate], upstream: Sequence[str],
            report: QualityReport) -> str:
    assessed = asdict(report)
    del assessed["digest"]
    assessed["evaluated_on"] = report.evaluated_on.isoformat()
    body = {"format": "quality-report-v2", "policy": policy_fingerprint(policy),
            "candidates": [_candidate_key(candidate) for candidate in cands],
            "upstream": list(upstream), "report": assessed}
    blob = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()


def evaluate(policy: QualityPolicy, candidates: Sequence[Candidate], *, subject: str, today: date,
             upstream_reasons: Sequence[str] = ()) -> QualityReport:
    """Évalue ``candidates`` de ``subject`` selon ``policy`` au jour ``today`` (fourni : rejouable).

    ``subject`` identifie ce qui est jugé (empreinte du document, ou dossier et version) :
    une décision humaine porte sur un sujet, pas sur un jour d'évaluation.
    """
    if not SUBJECT.fullmatch(subject):
        raise ValueError("sujet invalide")
    if len(candidates) > MAX_CANDIDATES:
        raise ValueError("trop de valeurs candidates")
    candidates = sorted(candidates, key=_candidate_key)
    upstream_reasons = [r[:200] for r in upstream_reasons]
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
        code, separator, name = reason.partition(":")
        if separator and name in declared and code in {
            "montant_ambigu", "divergence_ocr", "date_contradictoire", "devise_multiple",
        }:
            field_candidates = by_field.get(name, [])
            if not any(candidate.origin == "human" for candidate in field_candidates):
                state.values.pop(name, None)
                state.add(code, "block", policy.rule(name), f"Extraction : {reason}", field_candidates)
        else:
            state.add("upstream_review", "review", None, f"Extraction : {reason}")
    if not candidates:
        state.add("no_values", "block", None, "Aucune valeur proposée : rien ne peut être validé.")
    passed, skipped = _checks(state)
    decision: Decision = ("blocked" if any(i.severity == "block" for i in state.issues)
                          else "review" if state.issues else "ready")
    report = QualityReport(
        subject=subject, policy_id=policy.id, app=policy.app, decision=decision,
        values=_normalized(state, currency),
        issues=tuple(state.issues), checks_passed=tuple(passed), checks_skipped=tuple(skipped),
        ignored_fields=ignored, corrected_fields=tuple(sorted(state.corrected)), evaluated_on=today,
        digest="")
    return replace(report, digest=_digest(policy, candidates, upstream_reasons, report))


def from_analysis(analysis: DocumentAnalysis) -> tuple[list[Candidate], list[str]]:
    """Conserve les lectures contradictoires et l'origine du texte qui a alimenté la règle."""
    pages = {page.number: page for page in analysis.extraction.pages}
    candidates: list[Candidate] = []
    for extracted in analysis.fields:
        page = pages[extracted.page]
        origin: Origin = "ocr" if page.method in _OCR_METHODS else "rule"
        ocr_confidence = extracted.ocr_confidence if extracted.ocr_confidence is not None else page.confidence
        confidence = (min(extracted.confidence, round(ocr_confidence)) if ocr_confidence is not None
                      else extracted.confidence)
        candidates.append(Candidate(
            extracted.name, extracted.value, confidence, origin,
            extracted.page, extracted.evidence, extracted.method or page.method,
        ))
        for alternate in extracted.alternate_readings:
            if alternate.value is not None:
                candidates.append(Candidate(
                    extracted.name, alternate.value, round(alternate.ocr_confidence or 0),
                    origin, alternate.page, alternate.evidence, alternate.method,
                ))
    return candidates, list(analysis.review_reasons)
