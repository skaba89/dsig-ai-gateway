"""Extraction de factures et brouillons comptables déterministes pour Kora."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext

from ..types import OcrResult

_MINOR_UNITS = {"GNF": 0, "XOF": 0, "EUR": 2, "USD": 2}
_CURRENCY = re.compile(r"\b(?:GNF|FG|XOF|EUR|USD)\b", re.IGNORECASE)
# « FG » (franc guinéen) est l'abréviation usuelle de GNF sur les factures locales.
_CURRENCY_ALIASES = {"FG": "GNF"}
# « TVA 18 % », « TVA (18%) » : le taux fait partie du libellé, pas de la valeur.
_RATE = re.compile(r"\s*\(?\s*\d{1,2}(?:[.,]\d{1,2})?\s*%\s*\)?")
# « Facture N° FA-1 » sans deux-points.
_REFERENCE_LINE = re.compile(r"^facture\s+n\s?[°oº]\.?\s*([A-Za-z0-9][A-Za-z0-9/_.-]*)$", re.IGNORECASE)
_NUMBER = re.compile(r"[0-9][0-9., ]{0,26}")
_DATE = re.compile(r"([0-9]{2})/([0-9]{2})/([0-9]{4})")
_ALIASES = {
    "fournisseur": "supplier", "supplier": "supplier",
    "date de facture": "issued_on", "date facture": "issued_on", "invoice date": "issued_on",
    "facture n°": "reference", "facture no": "reference", "numero de facture": "reference",
    "reference facture": "reference", "invoice number": "reference",
    "devise": "currency", "currency": "currency",
    "total ttc": "total", "net a payer": "total", "amount due": "total",
    "total ht": "net", "sous-total": "net", "subtotal": "net",
    "total tva": "tax", "montant tva": "tax", "tax amount": "tax", "tva": "tax",
    "date": "issued_on",
    "objet": "description", "designation": "description", "description": "description",
}


@dataclass(frozen=True)
class InvoiceEvidence:
    field: str
    page: int
    excerpt: str


@dataclass(frozen=True)
class InvoiceFingerprint:
    sha256: str
    supplier_reference: tuple[str, str, str] | None


@dataclass(frozen=True)
class InvoiceDraft:
    sha256: str
    supplier: str | None
    reference: str | None
    issued_on: date | None
    currency: str | None
    total: Decimal | None
    net: Decimal | None
    tax: Decimal | None
    descriptions: tuple[str, ...]
    evidence: tuple[InvoiceEvidence, ...]
    issues: tuple[str, ...]
    warnings: tuple[str, ...]

    @property
    def fingerprint(self) -> InvoiceFingerprint:
        identity = None
        if self.supplier and self.reference and self.currency:
            identity = (_normalize(self.supplier), _normalize(self.reference), self.currency)
        return InvoiceFingerprint(self.sha256, identity)


@dataclass(frozen=True)
class ExpenseRule:
    term: str
    category: str


@dataclass(frozen=True)
class PostingAccounts:
    expense: str
    payable: str
    tax: str | None = None

    def __post_init__(self) -> None:
        accounts = [self.expense, self.payable] + ([self.tax] if self.tax is not None else [])
        if any(not account.strip() for account in accounts) or len(set(accounts)) != len(accounts):
            raise ValueError("les comptes de suggestion doivent être renseignés et distincts")


@dataclass(frozen=True)
class PostingLine:
    account: str
    debit: Decimal = Decimal(0)
    credit: Decimal = Decimal(0)


@dataclass(frozen=True)
class PostingDraft:
    invoice: InvoiceDraft
    category: str
    accounts: PostingAccounts
    lines: tuple[PostingLine, ...]


@dataclass(frozen=True)
class ApprovedPosting:
    draft: PostingDraft
    reviewer_id: str


def _normalize(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


def _label(value: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFD", _normalize(value))
                   if not unicodedata.combining(ch))


def _read_date(value: str) -> date:
    if match := _DATE.fullmatch(value):
        day, month, year = match.groups()
        return date(int(year), int(month), int(day))
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("format de date non reconnu")
    return date.fromisoformat(value)


def _integer(value: str) -> str:
    separators = set(value) & {".", ",", " "}
    if not separators and value.isascii() and value.isdigit():
        return value
    if len(separators) == 1:
        sep = separators.pop()
        head, *rest = value.split(sep)
        groups_valid = all(len(group) == 3 and group.isdigit() for group in rest)
        if 1 <= len(head) <= 3 and head.isdigit() and groups_valid:
            return head + "".join(rest)
    raise ValueError("groupement du montant invalide")


def _amount(raw: str, currency: str) -> Decimal:
    value = " ".join(raw.split())
    if marker := _CURRENCY.search(value):
        if marker.start() and marker.end() != len(value):
            raise ValueError("devise au milieu du montant")
        value = (value[:marker.start()] + value[marker.end():]).strip()
    if not _NUMBER.fullmatch(value):
        raise ValueError("montant invalide")
    minor_units = _MINOR_UNITS[currency]
    if minor_units == 0 and re.search(r"[.,]0{1,2}$", value):
        value = value[:-3] if value[-3] in ".," else value[:-2]  # « 1 475 000,00 GNF »
    punctuation = max(value.rfind("."), value.rfind(","))
    if minor_units and punctuation >= 0:
        tail = value[punctuation + 1:]
        if 0 < len(tail) <= minor_units and tail.isdigit():
            return Decimal(f"{_integer(value[:punctuation])}.{tail}")
    return Decimal(_integer(value))


def _reconciles(total: Decimal, net: Decimal, tax: Decimal) -> bool:
    with localcontext() as context:
        context.prec = 32
        return total == net + tax


def extract_invoice(result: OcrResult, data: bytes) -> InvoiceDraft:
    raw: dict[str, list[str]] = {}
    evidence: list[InvoiceEvidence] = []
    for page in result["pages"]:
        for line in page["text"].splitlines():
            label, _, value = line.partition(":")
            field = _ALIASES.get(_RATE.sub("", _label(label)).strip())
            if field is None and (ref := _REFERENCE_LINE.match(line.strip())):
                field, value = "reference", ref.group(1)
            if field and value.strip():
                raw.setdefault(field, []).append(value.strip())
                evidence.append(InvoiceEvidence(field, page["number"], line.strip()))

    issues: list[str] = []

    def select(field: str, values: Iterable[str], parse=lambda value: value):
        try:
            candidates = list(dict.fromkeys(parse(value) for value in values))
        except ValueError:
            issues.append(f"invalid_{field}")
            return None
        if len(candidates) != 1:
            issues.append(f"{'ambiguous' if candidates else 'missing'}_{field}")
            return None
        return candidates[0]

    supplier = select("supplier", raw.get("supplier", ()))
    reference = select("reference", raw.get("reference", ()))
    issued_on = select("issued_on", raw.get("issued_on", ()), _read_date)
    currencies = [value.upper() for value in raw.get("currency", ())]
    for field in ("total", "net", "tax"):
        for value in raw.get(field, ()):
            currencies.extend(c.upper() for c in _CURRENCY.findall(value))
    currencies = [_CURRENCY_ALIASES.get(c, c) for c in currencies]
    currency = select("currency", currencies)
    total = net = tax = None
    if currency not in _MINOR_UNITS:
        if currency is not None:
            issues.append("unsupported_currency")
        currency = None
    else:
        total, net, tax = (
            select(field, raw.get(field, ()), lambda value: _amount(value, currency))
            for field in ("total", "net", "tax")
        )
    if total is not None and net is not None and tax is not None and not _reconciles(total, net, tax):
        issues.append("inconsistent_total")
    if net is not None and net <= 0:
        issues.append("nonpositive_net")

    return InvoiceDraft(
        hashlib.sha256(data).hexdigest(), supplier, reference, issued_on, currency, total, net, tax,
        tuple(raw.get("description", ())), tuple(evidence), tuple(issues), tuple(result.get("warnings", [])),
    )


def is_duplicate(invoice: InvoiceDraft, existing: Iterable[InvoiceFingerprint]) -> bool:
    current = invoice.fingerprint
    return any(prior.sha256 == current.sha256 or (
        current.supplier_reference is not None and current.supplier_reference == prior.supplier_reference
    ) for prior in existing)


def classify_expense(invoice: InvoiceDraft, rules: Iterable[ExpenseRule]) -> str | None:
    """Propose une catégorie si un seul résultat ressort des règles définies par Kora."""
    descriptions = [_normalize(value) for value in invoice.descriptions]
    categories = {
        rule.category for rule in rules if rule.term.strip() and rule.category.strip() and any(
            re.search(rf"(?<!\w){re.escape(_normalize(rule.term))}(?!\w)", description)
            for description in descriptions
        )
    }
    return categories.pop() if len(categories) == 1 else None


def suggest_posting(
    invoice: InvoiceDraft, category: str, accounts: PostingAccounts, existing: Iterable[InvoiceFingerprint],
) -> PostingDraft:
    """Établit une suggestion équilibrée avec les comptes fournis par Kora."""
    if invoice.issues or not all((invoice.currency, invoice.supplier, invoice.reference, invoice.issued_on)):
        raise ValueError("facture à corriger avant proposition comptable")
    total, net, tax = invoice.total, invoice.net, invoice.tax
    if (
        total is None or net is None or tax is None
        or not all(amount.is_finite() for amount in (total, net, tax))
        or net <= 0 or tax < 0 or not _reconciles(total, net, tax)
    ):
        raise ValueError("montants de la facture incomplets ou incohérents")
    if is_duplicate(invoice, existing):
        raise ValueError("doublon potentiel à examiner")
    if not category.strip():
        raise ValueError("catégorie de dépense obligatoire")
    lines = [PostingLine(accounts.expense, debit=net)]
    if tax:
        if accounts.tax is None:
            raise ValueError("compte de taxe obligatoire pour cette facture")
        lines.append(PostingLine(accounts.tax, debit=tax))
    lines.append(PostingLine(accounts.payable, credit=total))
    return PostingDraft(invoice, category, accounts, tuple(lines))


def approve_posting(
    draft: PostingDraft, reviewer_id: str, existing: Iterable[InvoiceFingerprint],
) -> ApprovedPosting:
    """Enregistre la décision explicite et vérifie à nouveau les montants et doublons."""
    reviewer = reviewer_id.strip()
    if not reviewer:
        raise ValueError("identifiant du validateur obligatoire")
    if suggest_posting(draft.invoice, draft.category, draft.accounts, existing) != draft:
        raise ValueError("la suggestion comptable a été modifiée")
    return ApprovedPosting(draft, reviewer)
