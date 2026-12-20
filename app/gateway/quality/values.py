"""Lecture déterministe des montants, devises et dates (V31).

Chaque fonction rend soit une valeur certaine, soit un problème nommé. Elle ne
devine jamais : une écriture qui admet deux lectures (``1,500`` en euros vaut-il
1,5 ou 1 500 ?) est signalée comme ambiguë, et c'est l'humain qui tranche.
Montants en ``Decimal`` exclusivement ; aucune conversion par ``float``.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

# Nombre de décimales légales par devise (ISO 4217).
MINOR_UNITS: dict[str, int] = {"GNF": 0, "XOF": 0, "EUR": 2, "USD": 2}
# Écritures courantes en Guinée et en zone UEMOA, ramenées au code ISO.
CURRENCY_ALIASES: dict[str, str] = {
    "GNF": "GNF", "FG": "GNF", "FGN": "GNF", "FRANC GUINEEN": "GNF", "FRANCS GUINEENS": "GNF",
    "XOF": "XOF", "FCFA": "XOF", "F CFA": "XOF", "CFA": "XOF",
    "EUR": "EUR", "€": "EUR", "EURO": "EUR", "EUROS": "EUR",
    "USD": "USD", "US$": "USD", "DOLLAR": "USD", "DOLLARS": "USD",
}
MAX_RAW = 64

_SPACES = re.compile(r"[\s']+")
_SPACED_TAIL = re.compile(r"\d{3}(?:[.,]\d+)?")
_DIGITS_AND_SEPARATORS = re.compile(r"[0-9][0-9.,]*")
_MONTHS = {
    "janvier": 1, "janv": 1, "fevrier": 2, "fevr": 2, "fev": 2, "mars": 3, "avril": 4, "avr": 4,
    "mai": 5, "juin": 6, "juillet": 7, "juil": 7, "aout": 8, "septembre": 9, "sept": 9,
    "octobre": 10, "oct": 10, "novembre": 11, "nov": 11, "decembre": 12, "dec": 12,
}
_ISO = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_NUMERIC_DMY = re.compile(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2}|\d{4})")
_WORDED = re.compile(r"(\d{1,2})(?:er)?\s+([a-z]+)\.?\s+(\d{4})")


@dataclass(frozen=True)
class Problem:
    """Pourquoi une valeur n'est pas certaine. ``code`` est stable (API, tests)."""

    code: str
    detail: str


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c))


def normalize_currency(raw: str) -> str | Problem:
    key = " ".join(_fold(raw).upper().replace(".", " ").split())
    if not key:
        return Problem("missing_currency", "devise absente")
    code = CURRENCY_ALIASES.get(key)
    if code is None:
        return Problem("unsupported_currency", "devise non prise en charge")
    return code


def _strip_currency(value: str) -> tuple[str, str | None] | Problem:
    """Retire la devise placée en tête ou en fin ; ailleurs, le montant est refusé."""
    upper = _fold(value).upper()
    found: list[tuple[int, int, str]] = []
    for alias, code in sorted(CURRENCY_ALIASES.items(), key=lambda kv: -len(kv[0])):
        pattern = rf"(?<![A-Z]){re.escape(alias)}(?![A-Z])" if alias[0].isalpha() else re.escape(alias)
        for m in re.finditer(pattern, upper):
            if not any(s <= m.start() < e or s < m.end() <= e for s, e, _ in found):
                found.append((m.start(), m.end(), code))
    if not found:
        return upper, None
    if len({code for _, _, code in found}) > 1:
        return Problem("conflicting_currency", "plusieurs devises dans le même montant")
    if len(found) > 1:
        return Problem("invalid_amount", "devise répétée dans le montant")
    start, end, code = found[0]
    if upper[:start].strip() and upper[end:].strip():
        return Problem("invalid_amount", "devise au milieu du montant")
    return (upper[:start] + upper[end:]).strip(), code


@dataclass(frozen=True)
class Amount:
    value: Decimal
    currency: str | None  # devise lue dans le montant lui-même, s'il y en a une


def parse_amount(raw: str, currency: str | None) -> Amount | Problem:
    """Lit un montant écrit à la française, à l'anglaise ou normalisé (``"1475000.00"``).

    ``currency`` est la devise du document (code ISO) ; elle fixe le nombre de
    décimales admis. Sans devise connue, une écriture à séparateur unique suivi de
    trois chiffres reste ambiguë.
    """
    text = " ".join(raw.split())[:MAX_RAW + 1]
    if not text:
        return Problem("missing_value", "montant absent")
    if len(text) > MAX_RAW:
        return Problem("invalid_amount", "montant trop long")
    # NFKD converts superscripts and circled digits into ordinary amount digits.
    if any(c.isnumeric() and not c.isdecimal() for c in text):
        return Problem("invalid_amount", "chiffres non décimaux dans le montant")
    stripped = _strip_currency(text)
    if isinstance(stripped, Problem):
        return stripped
    text, inline = stripped
    if inline and currency and inline != currency:
        return Problem("conflicting_currency", "devise du montant différente de celle du document")
    currency = currency or inline
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative, text = True, text[1:-1].strip()
    if text[:1] in "-−":
        negative, text = True, text[1:].strip()
    chunks = _SPACES.split(text.strip())
    if len(chunks) > 1 and not (
        len(chunks[0]) <= 3 and chunks[0].isdigit()
        and all(len(c) == 3 and c.isdigit() for c in chunks[1:-1]) and _SPACED_TAIL.fullmatch(chunks[-1])
    ):
        return Problem("invalid_amount", "groupement des milliers irrégulier")
    compact = "".join(chunks)
    if not compact or not _DIGITS_AND_SEPARATORS.fullmatch(compact):
        return Problem("invalid_amount", "montant illisible")
    value = _read_number(compact, text, currency)
    if isinstance(value, Problem):
        return value
    if negative:
        return Problem("negative_amount", "montant négatif (avoir ?) : non pris en charge automatiquement")
    return Amount(value, inline)


def _groups_ok(head: str, groups: list[str]) -> bool:
    return 1 <= len(head) <= 3 and head.isdigit() and all(len(g) == 3 and g.isdigit() for g in groups)


def _read_number(compact: str, spaced: str, currency: str | None) -> Decimal | Problem:
    minor = MINOR_UNITS.get(currency) if currency else None
    seps = [c for c in compact if c in ".,"]
    if not seps:
        return Decimal(compact)
    kinds = set(seps)
    last = max(compact.rfind("."), compact.rfind(","))
    head, tail = compact[:last], compact[last + 1:]
    if len(kinds) == 2:
        # Deux séparateurs : le dernier est décimal, l'autre groupe les milliers.
        group_sep = "," if compact[last] == "." else "."
        if compact[last] in head:
            return Problem("invalid_amount", "séparateurs incohérents")
        hparts = head.split(group_sep)
        if not _groups_ok(hparts[0], hparts[1:]) or not tail.isdigit():
            return Problem("invalid_amount", "groupement des milliers irrégulier")
        return _decimal_part("".join(hparts), tail, minor)
    sep = seps[0]
    if len(seps) > 1:  # même séparateur répété : forcément des milliers
        parts = compact.split(sep)
        if not _groups_ok(parts[0], parts[1:]):
            return Problem("invalid_amount", "groupement des milliers irrégulier")
        return Decimal("".join(parts))
    if not head or not tail.isdigit() or not head.isdigit():
        return Problem("invalid_amount", "montant illisible")
    if len(tail) != 3:
        return _decimal_part(head, tail, minor)
    # Séparateur unique suivi de 3 chiffres : milliers, ou 3 décimales ?
    if minor == 0 and len(head) <= 3:
        return Decimal(head + tail)  # GNF, XOF : pas de décimales, donc des milliers
    if minor is None or len(head) <= 3:
        return Problem("ambiguous_amount", f"« {spaced} » peut se lire avec ou sans décimales")
    return Problem("invalid_amount", "trop de décimales pour la devise")


def _decimal_part(integer: str, fraction: str, minor: int | None) -> Decimal | Problem:
    if minor is not None and len(fraction) > minor:
        if minor == 0 and set(fraction) == {"0"}:
            return Decimal(integer)  # « 1 500,00 GNF » : centimes nuls tolérés
        return Problem("invalid_amount", "trop de décimales pour la devise")
    try:
        return Decimal(f"{integer}.{fraction}")
    except InvalidOperation:  # pragma: no cover - chiffres déjà vérifiés
        return Problem("invalid_amount", "montant illisible")


def parse_date(raw: str) -> date | Problem:
    """ISO ``AAAA-MM-JJ``, ``JJ/MM/AAAA`` (convention guinéenne) ou « 1er mars 2026 ».

    Une année sur deux chiffres est ambiguë (siècle) : elle n'est pas devinée.
    """
    text = " ".join(_fold(raw).lower().split())[:MAX_RAW]
    if not text:
        return Problem("missing_value", "date absente")
    try:
        if m := _ISO.fullmatch(text):
            return date(int(m[1]), int(m[2]), int(m[3]))
        if m := _NUMERIC_DMY.fullmatch(text):
            if len(m[3]) == 2:
                return Problem("ambiguous_date", "année sur deux chiffres")
            return date(int(m[3]), int(m[2]), int(m[1]))
        if m := _WORDED.fullmatch(text):
            month = _MONTHS.get(m[2])
            if month is None:
                return Problem("invalid_date", "mois inconnu")
            return date(int(m[3]), month, int(m[1]))
    except ValueError:
        return Problem("invalid_date", "date inexistante au calendrier")
    return Problem("invalid_date", "format de date non reconnu")
