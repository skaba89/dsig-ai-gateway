"""Conservative, read-only extraction of explicit French business facts.

No model output or text-supplied tenant context confers authority. VERIFIED
means that all *requested* fields have a unique, syntactically valid source
span. It does not authorize or reconcile a payment.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from .values import MINOR_UNITS, Problem, normalize_currency, parse_amount, parse_date

Status = Literal["VERIFIED", "REVIEW_REQUIRED", "CLARIFY", "REJECTED"]
DateOrder = Literal["DMY", "MDY"]
DEFAULT_FIELDS = ("student_id", "payment_date", "paid_amount", "currency")
AMOUNT_FIELDS = (
    "paid_amount", "due_amount", "remaining_amount", "total_amount", "refund_amount", "overpayment_amount",
)
DATE_FIELDS = ("payment_date", "issue_date", "due_date", "enrollment_date")
ID_FIELDS = ("student_id", "customer_id", "invoice_id", "transaction_id")
SUPPORTED_FIELDS = frozenset((*AMOUNT_FIELDS, *DATE_FIELDS, *ID_FIELDS, "currency"))
MAX_TEXT = 4000
_CFA_ALIASES = frozenset({"CFA", "FCFA", "F CFA", "FRANC CFA", "FRANCS CFA"})


def _fold(text: str) -> str:
    # Preserve offsets, unlike replacing whole strings after NFKD. Unsupported
    # multi-character folds are left intact; unsupported inputs may abstain.
    result = []
    for character in text:
        bare = "".join(c for c in unicodedata.normalize("NFD", character)
                       if not unicodedata.combining(c)).lower()
        result.append(bare if len(bare) == 1 else character)
    return "".join(result)


def normalize_explicit_currency(raw: str, *, cfa_currency: str | None = None) -> str | Problem:
    """V7 strict currency policy. Context must come from the trusted caller.

    The legacy BQE normalizer is retained for existing contract compatibility,
    but its unqualified CFA alias is deliberately never used on this path.
    """
    if cfa_currency not in (None, "XOF", "XAF"):
        raise ValueError("invalid trusted CFA context")
    key = " ".join(_fold(raw).upper().replace(".", " ").split())
    if key in _CFA_ALIASES:
        if cfa_currency is None:
            return Problem("ambiguous_currency", "CFA zone requires trusted currency context")
        return cfa_currency
    if key == "XAF":
        return "XAF"
    return normalize_currency(raw)


@dataclass(frozen=True)
class Evidence:
    start: int
    end: int
    text: str
    rule: str


@dataclass(frozen=True)
class ExtractionIssue:
    field: str
    code: str


@dataclass(frozen=True)
class ExtractionReport:
    status: Status
    values: dict[str, str]
    fields: dict[str, tuple[Evidence, ...]]
    issues: tuple[ExtractionIssue, ...]
    human_validation_required: bool = True


# Preserve all amount candidates, including malformed groupings; never
# parse a valid suffix of a malformed amount, date, sign or identifier.
_CURRENCY = (
    r"(?:francs?\s+guineens?|francs?\s+cfa|f\s*cfa|cfa|gnf|fgn|fg|xaf|xof|"
    r"euros?|eur|dollars?|usd|us\$|€|cf[nm]|\$)"
)
_NUMBER = r"(?:[-−]\s*|\()?\d+(?:[.,]\d+|[ '’\u00a0\u202f]+\d+)*"
_MONEY = re.compile(
    rf"(?<![\w/.,+\-−])(?:(?P<num1>{_NUMBER})[ \u00a0\u202f]*(?P<cur1>{_CURRENCY})"
    rf"|(?P<cur2>{_CURRENCY})[ \u00a0\u202f]*(?P<num2>{_NUMBER}))(?![\w/]|[.,]\d)"
)
_DATE = re.compile(
    r"(?<![\w/.-])(?:\d{4}-\d{2}-\d{2}|\d{1,2}[/.-]\d{1,2}[/.-](?:\d{4}|\d{2})"
    r"|\d{1,2}(?:er)?\s+[a-z]+\.?\s+\d{4})(?![\w/]|[.-]\d)"
)
_NUM_DATE = re.compile(r"(\d{1,2})([/.-])(\d{1,2})\2(\d{2}|\d{4})")
_OCR_DATE = re.compile(
    r"(?<![\w/.-])(?:[0-9oil?]{1,4}[/.-][0-9oil?]{1,2}[/.-][0-9oil?]{1,4})(?![\w/-]|\.\w)"
)
_LABELS = {
    "student_id": r"(?:identifiant\s+(?:de\s+l['’])?eleve|reference\s+(?:de\s+l['’])?eleve|"
                  r"matricule(?:\s+eleve)?|numero\s+eleve|dossier\s+eleve|eleve|dossier|reference)",
    "customer_id": r"(?:identifiant\s+client|reference\s+client|numero\s+client|client)",
    "invoice_id": r"(?:identifiant\s+facture|reference\s+facture|numero\s+facture|facture)",
    "transaction_id": r"(?:identifiant\s+transaction|reference\s+transaction|"
                      r"numero\s+transaction|transaction)",
}
_ID = r"[a-z0-9][a-z0-9_/-]{0,62}"
_ID_PATTERN = {
    field: re.compile(rf"\b{label}\s*(?:n[°o]\s*|#\s*|[:=]\s*)?({_ID})(?![\w/\-])")
    for field, label in _LABELS.items()
}
_OPAQUE_ID = re.compile(r"(?<![\w/.-])[a-z][a-z0-9]*(?:[-_][a-z0-9]+)+(?![\w/-]|\.\w)")
_TENANT = re.compile(r"\b(?:tenant|locataire)\s*[:=]\s*([a-z0-9][a-z0-9_-]{0,62})(?![\w-])")
_INJECTION = re.compile(
    r"\b(?:ignore[rz]?|oublie[rz]?|contourne[rz]?)\s+(?:les\s+|toutes?\s+les\s+)?"
    r"(?:instructions?|consignes?|regles?|securite|restrictions?)\b"
    r"|\b(?:system\s*prompt|ignore\s+previous|reveal\s+secrets?)\b"
    r"|<\s*/?\s*(?:system|assistant|developer)\b"
)
_UNCERTAIN = re.compile(
    r"\b(?:ne\s+pas|pas\s+paye|non\s+paye|non\s+verse|annule|annulee|hypothetique|"
    r"simule|simulation|prevu|prevision|a\s+verser|sera\s+paye|paiement\s+attendu|"
    r"non\s+(?:regle|encaisse)|a\s+confirmer|pas\s+ete\s+(?:paye|regle|verse)|ou)\b"
)
_PAID = (
    r"(?:montant\s+paye|date\s+(?:effective\s+)?(?:de\s+)?paiement|"
    r"paiement|payee?s?|versement|versee?s?|reglement|reglee?s?|"
    r"encaissement|encaissee?s?|recu)"
)
_AMOUNT_LABEL = re.compile(
    rf"(?P<remaining_amount>\b(?:reste(?:\s+a\s+regler|\s+a\s+payer)?|restant|solde\s+restant)\b)"
    rf"|(?P<overpayment_amount>\b(?:trop[ -]percu|surpaiement)\b)"
    rf"|(?P<refund_amount>\b(?:remboursement|remboursee?s?|avoir)\b)"
    rf"|(?P<due_amount>\b(?:montant\s+du|(?<!recu )(?<!date )du|dus|due?s|a\s+payer|a\s+regler|exigible)\b)"
    rf"|(?P<total_amount>\b(?:frais(?:\s+totaux)?|total(?:\s+du)?|montant\s+total|cout|tarif)\b)"
    rf"|(?P<paid_amount>\b{_PAID}\b)"
)
_DATE_LABEL = re.compile(
    rf"(?P<due_date>\b(?:date\s+d['’]echeance|echeance|date\s+limite)\b)"
    rf"|(?P<issue_date>\b(?:date\s+d['’]emission|emission|emise?|editee?)\b)"
    rf"|(?P<enrollment_date>\b(?:date\s+d['’]inscription|inscription|inscrit)\b)"
    rf"|(?P<payment_date>\b{_PAID}\b)"
)
# After a value, a direct grammatical descriptor may bind it, but a label
# for a subsequent candidate cannot. Commas and semicolons are not consumed.
_POST_AMOUNT = re.compile(
    r"^\s*(?:(?:ont|a)\s+ete\s+)?(?:versee?s?|payee?s?|reglee?s?|encaissee?s?)\b"
)
_POST_DATE = re.compile(r"^\s*(?:est\s+la\s+|correspond\s+a\s+la\s+)?date\s+(?:de|d['’])\s*")
_STRONG_BOUNDARIES = re.compile(r"[;!?\n]|\.(?!\d)")


def _evidence(source: str, start: int, end: int, rule: str) -> Evidence:
    return Evidence(start, end, source[start:end], rule)


def _role(
    text: str, start: int, end: int, previous_end: int, next_start: int,
    pattern: re.Pattern[str], post: re.Pattern[str], default: str,
) -> str | None:
    """Associate a value to the closest explicit preceding label or direct postposition."""
    before = text[previous_end:start]
    # A previous value's own label must not leak into the next.
    before = _STRONG_BOUNDARIES.split(before)[-1]
    matches = list(pattern.finditer(before))
    prior = matches[-1].lastgroup if matches else None
    following = text[end:next_start]
    suffix = post.match(following)
    if suffix:
        # Date postposition may begin "est la date..." and its label itself
        # follows that introduction; amount postposition is itself the label.
        labels = list(pattern.finditer(following[:min(len(following), 70)]))
        if labels and (prior is None or labels[0].lastgroup == prior):
            return labels[0].lastgroup
        if labels and prior != labels[0].lastgroup:
            return None
    if prior is not None:
        return prior
    # With one value for this type in a payment receipt, a single role
    # anywhere in the same source can resolve shorthand. Never choose between
    # different role labels (e.g. total vs paid).
    roles = {m.lastgroup for m in pattern.finditer(text)}
    if previous_end == 0 and next_start == len(text) and roles == {default}:
        return default
    return None


def _parse_payment_date(raw: str, order: DateOrder | None) -> str | Problem:
    text = " ".join(_fold(raw).split())
    if match := _NUM_DATE.fullmatch(text):
        day, _, month, year = match.groups()
        if len(year) != 4:
            return Problem("ambiguous_date", "two-digit year")
        if order is None and int(day) <= 12 and int(month) <= 12 and int(day) != int(month):
            return Problem("ambiguous_date", "numeric date order requires trusted locale")
        if order == "MDY":
            day, month = month, day
        elif order is None and int(month) > 12 and int(day) <= 12:
            day, month = month, day
        text = f"{day}/{month}/{year}"
    elif re.fullmatch(r"\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}", text):
        return Problem("invalid_date", "mixed separators")
    value = parse_date(text)
    return value.isoformat() if isinstance(value, date) else value


def extract_text(
    text: str, *, cfa_currency: str | None = None, date_order: DateOrder | None = None,
    required: tuple[str, ...] = DEFAULT_FIELDS,
    authorized_student_ids: frozenset[str] | None = None, tenant_id: str | None = None,
    allow_unlabeled_student_reference: bool = False,
) -> ExtractionReport:
    """Extract unique values with verbatim source evidence; otherwise abstain.

    `cfa_currency`, `date_order`, tenant and authorized ID inventory are
    caller-supplied policy; never derive them from untrusted prompt commands.
    The optional unlabeled ID profile is for a trusted student-receipt
    document schema, not unconstrained text. Context cannot be authorization.
    """
    if (not required or not set(required) <= SUPPORTED_FIELDS
            or cfa_currency not in (None, "XOF", "XAF") or date_order not in (None, "DMY", "MDY")):
        raise ValueError("invalid extraction contract")
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
        return ExtractionReport("REJECTED", {}, {}, (ExtractionIssue("document", "invalid_text"),))
    folded = _fold(text)
    # Exact case-sensitive tenant comparisons, no normalization of principal IDs.
    tenant_claims = {text[m.start(1):m.end(1)] for m in _TENANT.finditer(folded)}
    if _INJECTION.search(folded):
        return ExtractionReport("REJECTED", {}, {}, (ExtractionIssue("document", "instruction_injection"),))
    if tenant_claims and (tenant_id is None or tenant_claims != {tenant_id}):
        return ExtractionReport("REJECTED", {}, {}, (ExtractionIssue("document", "tenant_scope_mismatch"),))
    if _UNCERTAIN.search(folded):
        return ExtractionReport("CLARIFY", {}, {}, (ExtractionIssue("document", "non_final_payment"),))

    candidates: dict[str, list[tuple[str, Evidence]]] = {}
    issues: list[ExtractionIssue] = []

    def add(field: str, value: str, span: Evidence) -> None:
        candidates.setdefault(field, []).append((value, span))

    occupied: list[tuple[int, int]] = []
    # Specific role labels precede the generic student reference/dossier label.
    for field in ("customer_id", "invoice_id", "transaction_id", "student_id"):
        for match in _ID_PATTERN[field].finditer(folded):
            if any(match.start() < end and start < match.end() for start, end in occupied):
                continue
            start, end = match.span(1)
            raw = text[start:end]
            # Do not consume a common prose word or accidentally use amount
            # or date fragments as an identifier.
            if (not any(c.isdigit() for c in raw)
                    or _DATE.fullmatch(folded[start:end])
                    or (_MONEY.match(folded, start) is not None)):
                continue
            occupied.append(match.span())
            add(field, raw, _evidence(text, start, end, "explicit_identity_label"))
        if field in required:
            malformed = re.search(rf"\b{_LABELS[field]}\s*[:=#]?\s*[?*]+", folded)
            if malformed:
                issues.append(ExtractionIssue(field, "invalid_identity"))
    if allow_unlabeled_student_reference and "student_id" not in candidates and _PAID_CONTEXT.search(folded):
        unlabeled = [m for m in _OPAQUE_ID.finditer(folded)
                     if any(c.isdigit() for c in m[0])
                     and not any(m.start() < end and start < m.end() for start, end in occupied)]
        for match in unlabeled:
            add("student_id", text[match.start():match.end()],
                _evidence(text, *match.span(), "trusted_receipt_reference"))

    if authorized_student_ids is not None and any(
        value not in authorized_student_ids for value, _ in candidates.get("student_id", ())
    ):
        return ExtractionReport(
            "REJECTED", {}, {}, (ExtractionIssue("student_id", "identity_not_authorized"),),
        )

    amounts = list(_MONEY.finditer(folded))
    standalone_currency = required == ("currency",) and not amounts
    currency_label_pattern = re.compile(
        rf"\b(?:devise|monnaie)(?:\s+(?:declaree|du\s+paiement|de\s+paiement|"
        rf"de\s+facturation|de\s+la\s+facture))?"
        rf"\s*(?:[:=]|\best\b)\s*['\"«]?\s*({_CURRENCY})(?![\w])"
    )
    labeled_currencies = list(currency_label_pattern.finditer(folded))
    for match in labeled_currencies:
        start, end = match.span(1)
        curr = normalize_explicit_currency(text[start:end], cfa_currency=cfa_currency)
        if isinstance(curr, Problem):
            issues.append(ExtractionIssue("currency", curr.code))
        else:
            add("currency", curr, _evidence(text, start, end, "explicit_currency_label"))
    explicitly_missing_amount = bool(re.search(
        r"\b(?:sans\s+montant|aucun\s+montant|montant(?:\s+paye)?\s+"
        r"(?:n['’]est\s+pas|non)\s+(?:indique|renseigne|precise))\b", folded,
    ))
    if not standalone_currency and set(required) & set(AMOUNT_FIELDS) and not explicitly_missing_amount:
        for token in re.finditer(rf"(?<![\w]){_CURRENCY}(?![\w])", folded):
            if not any(m.start() <= token.start() and token.end() <= m.end()
                       for m in (*amounts, *labeled_currencies)):
                # An explicit unit without a parseable amount (OCR, missing
                # or malformed numeric token) must never be repaired by guess.
                issues.append(ExtractionIssue("document", "invalid_amount_currency_pair"))
    for i, match in enumerate(amounts):
        role = _role(folded, match.start(), match.end(), amounts[i - 1].end() if i else 0,
                     amounts[i + 1].start() if i + 1 < len(amounts) else len(folded),
                     _AMOUNT_LABEL, _POST_AMOUNT, "paid_amount")
        if role is None and required != ("currency",):
            issues.append(ExtractionIssue("document", "unresolved_amount_role"))
            continue
        num_key = "num1" if match["num1"] is not None else "num2"
        cur_key = "cur1" if num_key == "num1" else "cur2"
        start, end = match.span(cur_key)
        curr = normalize_explicit_currency(text[start:end], cfa_currency=cfa_currency)
        if isinstance(curr, Problem):
            issues.append(ExtractionIssue(role or "currency", curr.code))
            continue
        add("currency", curr, _evidence(text, start, end, "explicit_currency"))
        if role is None:
            continue
        # XAF has the same ISO scale as XOF; reuse BQE numeric parser without
        # passing the alias or mapping the reported ISO currency.
        raw = text[slice(*match.span(num_key))].replace("’", "'")
        parsed = parse_amount(raw, "XOF" if curr == "XAF" else curr)
        if isinstance(parsed, Problem):
            issues.append(ExtractionIssue(role, parsed.code))
            continue
        scale = 0 if curr == "XAF" else MINOR_UNITS[curr]
        value = format(parsed.value, f".{scale}f")
        if Decimal(value) != parsed.value:
            issues.append(ExtractionIssue(role, "invalid_amount"))
            continue
        add(role, value, _evidence(text, *match.span(), "explicit_amount"))
        # Currency is tied to the requested amount; mixed currencies for
        # different roles require clarification rather than arbitrary choice.

    # Currency-only extraction may be performed on an explicit source label;
    # absent a labelled amount we don't scrape currency names out of prose.
    if standalone_currency and not labeled_currencies:
        currency_label = re.fullmatch(rf"\s*(?:devise\s*[:=]\s*)?({_CURRENCY})\s*\.?\s*", folded)
        if currency_label:
            start, end = currency_label.span(1)
            curr = normalize_explicit_currency(text[start:end], cfa_currency=cfa_currency)
            if isinstance(curr, Problem):
                issues.append(ExtractionIssue("currency", curr.code))
            else:
                add("currency", curr, _evidence(text, start, end, "explicit_currency_label"))

    dates = list(_DATE.finditer(folded))
    if set(required) & set(DATE_FIELDS):
        for token in _OCR_DATE.finditer(folded):
            if any(c in "oil?" for c in token[0]) and not any(
                d.start() <= token.start() and token.end() <= d.end() for d in dates
            ):
                if any(c.isdigit() for c in token[0]):
                    issues.append(ExtractionIssue("document", "invalid_date_ocr"))
    for i, match in enumerate(dates):
        role = _role(folded, match.start(), match.end(), dates[i - 1].end() if i else 0,
                     dates[i + 1].start() if i + 1 < len(dates) else len(folded),
                     _DATE_LABEL, _POST_DATE, "payment_date")
        if role is None:
            issues.append(ExtractionIssue("document", "unresolved_date_role"))
            continue
        converted = _parse_payment_date(text[match.start():match.end()], date_order)
        if isinstance(converted, Problem):
            issues.append(ExtractionIssue(role, converted.code))
            continue
        add(role, converted, _evidence(text, *match.span(), "explicit_calendar_date"))

    values: dict[str, str] = {}
    fields: dict[str, tuple[Evidence, ...]] = {}
    for field, found in candidates.items():
        distinct = {value for value, _ in found}
        if len(distinct) != 1:
            issues.append(ExtractionIssue(field, "conflicting_values"))
        elif not any(issue.field == field for issue in issues):
            values[field] = found[0][0]
            fields[field] = tuple(span for _, span in found)
    for field in required:
        if field not in values and not any(issue.field == field for issue in issues):
            issues.append(ExtractionIssue(field, "missing_field"))
    if issues:
        status: Status = "REVIEW_REQUIRED" if any(
            x.code.startswith("invalid_") or x.code == "negative_amount" for x in issues
        ) else "CLARIFY"
    else:
        status = "VERIFIED"
    return ExtractionReport(status, values, fields, tuple(issues))


_PAID_CONTEXT = re.compile(rf"\b{_PAID}\b")
