"""Nombres et dates écrits en français : « 5 millions », « deux millions cinq cent mille », « 12 mai 2026 ».

Partagé par l'analyse documentaire (V23) et le contrôle des réponses RAG (V24). Rien n'est deviné :
une écriture non reconnue n'est pas rendue, à l'appelant de la traiter comme douteuse.
Toutes les fonctions attendent un texte passé par ``plain``.
"""
from __future__ import annotations

import re
import unicodedata
from decimal import Decimal

MAGNITUDES = {"mille": 10**3, "million": 10**6, "millions": 10**6, "milliard": 10**9, "milliards": 10**9}
MAGNITUDE_RE = re.compile(r" ?(mille|millions?|milliards?)\b", re.I)

_SMALL = {
    "un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "six": 6, "sept": 7, "huit": 8,
    "neuf": 9, "dix": 10, "onze": 11, "douze": 12, "treize": 13, "quatorze": 14, "quinze": 15, "seize": 16,
    "trente": 30, "quarante": 40, "cinquante": 50, "soixante": 60,
}
_WORD = "|".join(sorted([*_SMALL, *MAGNITUDES, "vingt", "vingts", "cent", "cents"], key=len, reverse=True))
_WORDED_RE = re.compile(rf"(?<![\w-])(?:{_WORD})(?:(?:[ -]+et)?[ \n-]+(?:{_WORD}))*(?![\w-])", re.I)

_MONTHS = {
    "janvier": 1, "janv": 1, "fevrier": 2, "fevr": 2, "fev": 2, "mars": 3, "avril": 4, "avr": 4, "mai": 5,
    "juin": 6, "juillet": 7, "juil": 7, "aout": 8, "septembre": 9, "sept": 9, "octobre": 10, "oct": 10,
    "novembre": 11, "nov": 11, "decembre": 12, "dec": 12,
}
_MONTH = "|".join(sorted(_MONTHS, key=len, reverse=True))
_YEAR = r"(?:19|20)\d{2}"
_DATE_RE = re.compile(
    rf"(?<![\w/.-])(?:(?P<iy>{_YEAR})-(?P<im>\d{{1,2}})-(?P<id>\d{{1,2}})"
    rf"|(?P<nd>\d{{1,2}})(?P<s>[/.-])(?P<nm>\d{{1,2}})(?P=s)(?P<ny>{_YEAR}|\d{{2}})"
    rf"|(?P<td>\d{{1,2}})(?:er)? +(?P<tm>{_MONTH})\b\.?(?: +(?P<ty>{_YEAR}))?"
    rf"|(?P<mm>{_MONTH})\b\.? +(?P<my>{_YEAR}))(?![\w/-])", re.I)

PartialDate = tuple[int | None, int, int | None]  # (année, mois, jour) ; None = non écrit


def plain(text: str) -> str:
    """Sans accents ; toutes les espaces horizontales, l'apostrophe et le signe moins ramenés à une forme."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return text.translate({0x09: " ", 0x2019: "'", 0x2212: "-"})


def _value(words: list[str]) -> int:
    total = group = 0
    for word in words:
        if word in ("vingt", "vingts"):
            group += 76 if group % 100 == 4 else 20  # quatre-vingts
        elif word in ("cent", "cents"):
            group = (group or 1) * 100
        elif word in MAGNITUDES:
            total += (group or 1) * MAGNITUDES[word]
            group = 0
        elif word != "et":
            group += _SMALL[word]
    return total + group


def worded_numbers(text: str) -> list[tuple[int, int, Decimal]]:
    """Nombres en lettres d'au moins mille : (début, fin, valeur). « un », « deux » seuls sont ignorés."""
    found = []
    for m in _WORDED_RE.finditer(text):
        words = re.split(r"[\s-]+", m.group().lower())
        if not any(w in MAGNITUDES for w in words):
            continue
        if words[0] in MAGNITUDES and re.search(r"\d ?$", text[:m.start()]):
            continue  # « 5 millions » : le chiffre porte la valeur
        found.append((*m.span(), Decimal(_value(words))))
    return found


def dates(text: str) -> list[tuple[int, int, PartialDate]]:
    """Dates écrites, même incomplètes (« 12 mai », « mai 2026 »). Convention guinéenne jour/mois/année."""
    found = []
    for m in _DATE_RE.finditer(text):
        g = m.groupdict()
        if g["iy"]:
            value = int(g["iy"]), int(g["im"]), int(g["id"])
        elif g["nd"]:
            year = int(g["ny"])
            value = year + 2000 if year < 100 else year, int(g["nm"]), int(g["nd"])
        elif g["td"]:
            value = int(g["ty"]) if g["ty"] else None, _MONTHS[g["tm"].lower()], int(g["td"])
        else:
            value = int(g["my"]), _MONTHS[g["mm"].lower()], None
        if 1 <= value[1] <= 12 and (value[2] is None or 1 <= value[2] <= 31):
            found.append((*m.span(), value))
    return found
