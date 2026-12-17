"""Intelligence documentaire deterministe (V23).

A partir du texte extrait (V05), propose : le type de document, les champs utiles
(numero, dates, montants, devise, NIF, RCCM) et des controles de coherence. Les
tableaux restent ceux de l'extraction structuree (``pages[].tables``).
Aucun modele, aucun appel reseau : des regles explicables, rejouables et
mesurees sur un corpus annote (``tests/doc_eval``).

Regle : la passerelle PROPOSE, l'application et l'humain DECIDENT. Chaque champ
porte sa ligne source et une confiance de regle ; ``review_reasons`` liste tout ce
qui doit etre relu. Le contenu du document n'est jamais journalise.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import get_args

from ..contracts import (
    AnalysisCheck,
    DocumentAnalysis,
    ExtractedField,
    OcrResult,
)
from ..contracts.documents import FieldName, FieldReading, OcrLineCheck, OcrPage
from ..numerals import MAGNITUDE_RE, MAGNITUDES, worded_numbers

MAX_LINES = 20_000
MAX_EVIDENCE = 160
LOW_OCR_CONFIDENCE = 60.0
CONF_SAME_LINE, CONF_NEXT_LINE, CONF_INFERRED = 90, 70, 50


# --- normalisation -----------------------------------------------------------

def fold(text: str) -> str:
    """Sans accents, casse conservee ; NBSP et espaces fines ramenes a l'espace."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[\u00a0\u202f\u2007\t]", " ", text)


class _Line:
    __slots__ = ("page", "raw", "norm", "low", "method", "confidence", "alternate")

    def __init__(self, page: OcrPage, raw: str, alternate: OcrLineCheck | None = None) -> None:
        self.page = page.number
        self.raw = raw.strip()
        self.norm = fold(self.raw)
        self.low = self.norm.lower()
        self.method = page.method
        self.confidence = alternate.primary_confidence if alternate else page.confidence
        self.alternate = alternate


def _lines(result: OcrResult) -> list[_Line]:
    out: list[_Line] = []
    for page in result.pages:
        checks = {check.line: check for check in page.line_checks}
        for index, raw in enumerate(page.text.splitlines(), start=1):
            if raw.strip():
                out.append(_Line(page, raw, checks.get(index)))
                if len(out) >= MAX_LINES:
                    return out
    return out


def _evidence(line: _Line) -> str:
    return line.raw[:MAX_EVIDENCE]


# --- classification ------------------------------------------------------------

# (motif sur texte normalise en minuscules, poids). Un motif compte une fois ;
# present dans les 5 premieres lignes (titre), son poids est double.
KIND_SIGNALS: dict[str, list[tuple[str, str, int]]] = {
    "facture": [("facture", r"\bfacture\b(?!\s*pro\s*-?\s*forma)", 4),
                ("net a payer", r"\bnet a payer\b", 2), ("echeance", r"\bechean", 1),
                ("total ttc", r"\b(?:total|montant) ttc\b", 1)],
    "devis": [("devis", r"\bdevis\b", 4), ("proforma", r"\bpro\s*-?\s*forma\b", 4),
              ("offre de prix", r"\boffre de prix\b", 2),
              ("validite de l'offre", r"\bvalidite de l.?offre\b", 2), ("valable", r"\bvalable\b", 1)],
    "bon_de_commande": [("bon de commande", r"\bbon de commande\b", 5),
                        ("commande n", r"\bcommande n", 2), ("livraison", r"\blivraison\b", 1)],
    "dao": [("dossier d'appel d'offres", r"\bdossier d.?appel d.?offres?\b", 5),
            ("appel d'offres", r"\bappel d.?offres?\b", 3), ("dao", r"\bdao\b", 3),
            ("soumission", r"\bsoumission", 2),
            ("date limite de depot", r"\bdate limite de (?:depot|remise)", 2),
            ("marche public", r"\bmarches? publics?\b", 2)],
    "contrat": [("contrat", r"\bcontrat\b", 4), ("entre les soussignes", r"\bentre les soussignes\b", 3),
                ("article 1", r"\barticle (?:1|premier)\b", 2),
                ("il a ete convenu", r"\bil a ete convenu\b", 2), ("les parties", r"\bles parties\b", 2),
                ("resiliation", r"\bresiliation\b", 1)],
    "releve_bancaire": [("releve de compte", r"\breleve (?:de compte|bancaire)\b", 5),
                        ("solde", r"\bsolde\b", 2), ("iban/rib", r"\b(?:iban|rib)\b", 2),
                        ("debit", r"\bdebit\b", 1), ("credit", r"\bcredit\b", 1)],
}
MIN_KIND_SCORE = 4
_KIND_RE = {k: [(label, re.compile(p), w) for label, p, w in v] for k, v in KIND_SIGNALS.items()}


def classify(lines: list[_Line]) -> tuple[str, int, list[str]]:
    head = "\n".join(line.low for line in lines[:5])
    body = "\n".join(line.low for line in lines)
    scores: dict[str, int] = {}
    signals: dict[str, list[str]] = {}
    for kind, patterns in _KIND_RE.items():
        score = 0
        for label, rx, weight in patterns:
            if rx.search(body):
                score += weight * (2 if rx.search(head) else 1)
                signals.setdefault(kind, []).append(label)
        scores[kind] = score
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    (top, best), (_, second) = ranked[0], ranked[1]
    if best < MIN_KIND_SCORE:
        return "autre", 0, []
    return top, round(100 * best / (best + second)), signals[top]


# --- valeurs -------------------------------------------------------------------

_SEP = r"[ .,']"
# Premier espace de milliers perdu par l'OCR : « 4950 000 » pour 4 950 000. Lu en entier, toujours signale.
_JOINED = r"\d{4,6}(?: \d{3})+(?!\d)"
# Un montant ne commence jamais au milieu d'un groupe de milliers (« 100 000 » ne
# donne pas « 000 ») ; signe « - » ou « − » accepte (avoirs).
_AMOUNT_RE = re.compile(
    rf"(?<![\w.,/\u2212-])(?<!\d[ .,'])(?P<sign>[-\u2212] ?)?"
    rf"(\d{{1,3}}(?:{_SEP}\d{{3}})+|{_JOINED}|\d+)(?:[.,](\d{{1,2}}))?(?![\d/%-])(?!\s*%)"
)
_JOINED_RE = re.compile(_JOINED)
_PERCENT = re.compile(r"\d+(?:[.,]\d+)?\s*%")
# Lettre collee au montant, sauf une devise : « 500K », « 12O00 ».
_GLUED = re.compile(r"(?!(?:GNF|FG|EUR|USD|XOF|F\s?CFA|F|TTC|HT)\b)[A-Za-z]", re.I)
# Premier groupe de milliers mal lu : « S 823 » pour 5 823, « l 500 000 » pour 1 500 000.
_MISREAD_HEAD = re.compile(r"(?<![\w'])[OoIlSsBZz|\]\[]{1,3}[ .,']?$")
_ASIDE = re.compile(r"\([^()]*[A-Za-z][^()]*\)")
# « 1,500 » : millier anglo-saxon ou 1,5 a la francaise ? Lu 1500, mais signale.
_AMBIGUOUS_RE = re.compile(r"^\d{1,3},\d{3}$")
# Fin utile d'une ligne etiquetee : on coupe aux parentheses explicatives
# (« (dont TVA ...) »), a la pagination, aux references et a une autre etiquette.
_TAIL_STOP = re.compile(r"\((?=\s*[a-z])|\bpage\b|\bref\b|\breference\b|\bdont\b|\bn\s?[o°]\b"
                        r"|\btva\b|\bht\b|\bttc\b|\btotal\b|\bnet a payer\b")
_DATE_NUM_RE = re.compile(
    r"(?<!\d)(?:(\d{1,2})[/.-](\d{1,2})[/.-]((?:19|20)\d{2})|((?:19|20)\d{2})-(\d{1,2})-(\d{1,2}))(?!\d)"
)
MONTHS = {"janvier": 1, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6, "juillet": 7,
          "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11, "decembre": 12}
_DATE_TXT_RE = re.compile(
    r"(?<!\d)(\d{1,2})(?:er)?\s+(" + "|".join(MONTHS) + r")\s+((?:19|20)\d{2})(?!\d)", re.I
)
CURRENCIES = [(r"\bGNF\b|\bFG\b|francs? guineens?", "GNF"), (r"\bEUR\b|€|\beuros?\b", "EUR"),
              (r"\bUSD\b|\$|\bdollars?\b", "USD"), (r"\bXOF\b|\bF\s?CFA\b", "XOF")]
_CURRENCY_RE = [(re.compile(p, re.I), code) for p, code in CURRENCIES]


# Jour amputé par une mauvaise lecture : « l5/03/2026 » ou « 1 5/03/2026 » n'est pas le 5 mars.
_CUT_DAY = re.compile(r"[OoIlSsBZz|\]\[]$|(?:^|[^\w/.-])[\dOoIl|] $")
_DATE_LIKE = re.compile(r"(?=\S*\d)\w{1,4}\s?[/.-]\s?\w{1,4}\s?[/.-]\s?\w{2}"
                        r"|\b(?:" + "|".join(MONTHS) + r")\b", re.I)


def _cut_day(text: str, m: re.Match[str]) -> bool:
    if re.match(r"\d{4}", m[0]):  # AAAA-MM-JJ : le jour est à la fin (« 2026-03-2B »)
        return bool(re.match(r"[OoIlSsBZz|\]\[]", text[m.end():]))
    return not re.match(r"\d{2}", m[0]) and bool(_CUT_DAY.search(text[:m.start()]))


def _dates(text: str) -> list[date]:
    found: list[tuple[int, date]] = []
    for m in _DATE_NUM_RE.finditer(text):
        if _cut_day(text, m):
            continue
        if m.group(1):
            d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        else:
            y, mo, d = int(m.group(4)), int(m.group(5)), int(m.group(6))
        try:
            found.append((m.start(), date(y, mo, d)))
        except ValueError:
            continue
    for m in _DATE_TXT_RE.finditer(text):
        if _cut_day(text, m):
            continue
        try:
            found.append((m.start(), date(int(m.group(3)), MONTHS[m.group(2).lower()], int(m.group(1)))))
        except ValueError:
            continue
    return [d for _, d in sorted(found, key=lambda t: t[0])]


def _blank_dates(text: str) -> str:
    for rx in (_DATE_NUM_RE, _DATE_TXT_RE):
        text = rx.sub(lambda m: " " * len(m.group(0)), text)
    return text


def _amounts(text: str) -> list[tuple[Decimal, bool]]:
    """Montants de la chaine, dans l'ordre : (valeur, ambigu). Negatif si signe
    « - » ou entre parentheses comptables « (100 000) ». « 5 millions » vaut 5 000 000.
    Un chiffre qui reste hors des montants lus (« 1 5O0 000 », « 500K ») rend tout douteux :
    la partie lue n'est alors qu'un morceau du nombre ecrit."""
    out: list[tuple[Decimal, bool]] = []
    text = _blank_dates(text).replace("\u2019", "'")
    rest = _PERCENT.sub(lambda m: " " * len(m.group()), text)
    for m in _AMOUNT_RE.finditer(text):
        whole, cents = m.group(2), m.group(3)
        try:
            value = Decimal(re.sub(_SEP, "", whole)) + (Decimal(cents) / (10 ** len(cents)) if cents else 0)
        except InvalidOperation:
            continue
        end = m.end()
        magnitude = MAGNITUDE_RE.match(text, end)
        if magnitude:
            if cents is None and _AMBIGUOUS_RE.match(whole):  # « 2,125 millions » : decimales
                value = Decimal(whole.replace(",", "."))
            value, end = value * MAGNITUDES[magnitude.group(1).lower()], magnitude.end()
        rest = rest[:m.start()] + " " * (m.end() - m.start()) + rest[m.end():]
        glued = _GLUED.match(text, end)
        before, after = text[:m.start()].rstrip(), text[end:].lstrip()
        if m.group("sign") or (before.endswith("(") and after.startswith(")")):
            value = -value
        misread = len(re.split(_SEP, whole)[0]) == 3 and _MISREAD_HEAD.search(text[:m.start()])
        out.append((value, bool(glued or misread or _JOINED_RE.fullmatch(whole)) or (
            cents is None and magnitude is None and bool(_AMBIGUOUS_RE.match(whole)))))
    if any(char.isdigit() for char in rest):
        out = [(value, True) for value, _ in out]
    return out


def format_amount(value: Decimal) -> str:
    value = value.quantize(Decimal("0.01"))
    return str(value.quantize(Decimal(1))) if value == value.to_integral() else str(value)


# --- champs etiquetes -------------------------------------------------------------

# Par champ : motifs d'etiquette par ordre de priorite (le premier qui trouve gagne).
AMOUNT_LABELS: dict[str, list[str]] = {
    "montant_ttc": [r"\bnet a payer\b", r"\btotal ttc\b", r"\bmontant ttc\b", r"\btotal a payer\b",
                    r"\bmontant total\b", r"\btotal general\b", r"(?<!sous-)(?<!sous )\btotal\b(?! ht)"],
    "montant_ht": [r"\btotal ht\b", r"\bmontant ht\b", r"\bsous[- ]total\b", r"\btotal hors taxes?\b"],
    "tva": [r"\btva\b(?!\s*(?:n|intra))", r"\btaxe sur la valeur ajoutee\b"],
}
DATE_LABELS: dict[str, list[str]] = {
    "date_echeance": [r"\bechean\w*", r"\ba payer avant\b", r"\bdate limite de paiement\b"],
    "date_limite_depot": [r"\bdate limite de (?:depot|remise|soumission)\b", r"\bau plus tard le\b",
                          r"\bdepot des offres\b", r"\bremise des offres\b"],
    "date_document": [r"\bdate\s*(?:de (?:la )?(?:facture|commande|emission|signature))?\s*:",
                      r"\bemise? le\b", r"\bfait a [^,\n]{1,40},? le\b", r"\bconakry,? le\b",
                      r"\bdu\b(?=\s*\d)", r"\bdate\b"],
}
_OTHER_DATE_LABELS = re.compile(
    "|".join(p for k in ("date_echeance", "date_limite_depot") for p in DATE_LABELS[k])
)
_NUMBER_RE = re.compile(
    r"(?:\bn\s?[o°º](?![a-z])\.?|\bnumero\b|\bnum\.|\bref(?:erence)?\b\.?)\s*[:#]?\s*"
    r"([A-Z0-9][A-Z0-9/_.-]*\d[A-Z0-9/_-]*|\d[A-Z0-9/_.-]*)",
    re.I,
)
_NUMBER_EXCLUDE = re.compile(r"\b(?:nif|rccm|tel|telephone|compte|iban|rib|article|lot)\b")
_NIF_RE = re.compile(r"\bNIF\s*(?:n\s?[o°º]\.?)?\s*[:.]?\s*([A-Z0-9][A-Z0-9/-]{4,24})", re.I)
_RCCM_RE = re.compile(r"\bRCCM\s*(?:n\s?[o°º]\.?)?\s*[:.]?\s*([A-Z0-9][A-Z0-9./-]{4,34}[A-Z0-9])", re.I)
_AMOUNT_LABEL_RE = {k: [re.compile(p) for p in v] for k, v in AMOUNT_LABELS.items()}
_DATE_LABEL_RE = {k: [re.compile(p) for p in v] for k, v in DATE_LABELS.items()}
_CRITICAL_LABEL = re.compile("|".join(
    pattern for patterns in (*DATE_LABELS.values(), *AMOUNT_LABELS.values()) for pattern in patterns
))
_CRITICAL_FIELDS = frozenset({*DATE_LABELS, *AMOUNT_LABELS})
KIND_NUMBER_WORDS = {
    "facture": r"factur", "devis": r"devis|forma", "bon_de_commande": r"commande",
    "dao": r"dao|appel|offres?", "contrat": r"contrat", "releve_bancaire": r"releve",
}


def _field(name: str, value: str, conf: int, line: _Line) -> ExtractedField:
    origin = "ocr" if line.method in {"tesseract", "paddleocr"} else "rule"
    return ExtractedField(name=name, value=value, confidence=conf, page=line.page, evidence=_evidence(line),
                          origin=origin, method=line.method, ocr_confidence=line.confidence)


def critical_ocr_lines(lines: list[str]) -> list[int]:
    """Repère les lignes à relire et les valeurs placées sous une étiquette seule."""
    selected: list[int] = []
    after_label = False
    for index, raw in enumerate(lines):
        norm = fold(raw).lower()
        label = _CRITICAL_LABEL.search(norm)
        if label or (after_label and any(char.isdigit() for char in norm)):
            selected.append(index)
        after_label = label is not None and not any(char.isdigit() for char in norm[label.end():])
    return selected


def unreadable_amount_word(words: list[str]) -> tuple[str, int] | None:
    """Localise un mot illisible entre une étiquette de montant et sa devise."""
    text = " ".join(fold(word).lower() for word in words)
    for field, labels in _AMOUNT_LABEL_RE.items():
        for label in labels:
            match = label.search(text)
            if match is None:
                continue
            tail = re.fullmatch(r"\s*:?\s*([a-z])\s+(\S+)\s*", text[match.end():])
            if tail is None or not any(pattern.fullmatch(tail[2]) for pattern, _ in _CURRENCY_RE):
                continue
            start = match.end() + tail.start(1)
            if text[start - 1].isspace():
                return field, len(text[:start].split())
    return None


def _after(rx: re.Pattern[str], line: _Line) -> str | None:
    m = rx.search(line.low)
    return None if m is None else line.norm[m.end():]


def _amount_tail(tail: str) -> list[tuple[Decimal, bool]]:
    tail = _ASIDE.sub(" ", tail)
    stop = _TAIL_STOP.search(tail.lower())
    return _amounts(tail[:stop.start()] if stop else tail)


def _labeled_amount(name: str, lines: list[_Line]) -> tuple[ExtractedField | None, bool]:
    """Premier montant apres l'etiquette, dans la partie utile de la ligne.
    Renvoie aussi « ambigu » : plusieurs montants restants ou notation douteuse ;
    la confiance tombe alors a 70 et un motif de relecture est ajoute."""
    for rx in _AMOUNT_LABEL_RE[name]:
        for i, line in enumerate(lines):
            if name == "montant_ttc" and re.search(r"\bsous[- ]total\b|\bht\b", line.low) \
                    and not re.search(r"\bttc\b|\bnet a payer\b", line.low):
                continue
            tail = _after(rx, line)
            if tail is None:
                continue
            found = _amount_tail(tail)
            if found:
                value, doubtful = found[0]
                ambiguous = len(found) > 1 or doubtful
                conf = CONF_NEXT_LINE if ambiguous else CONF_SAME_LINE
                return _field(name, format_amount(value), conf, line), ambiguous
            if line.alternate is not None:
                alternate = fold(line.alternate.text)
                label = rx.search(alternate.lower())
                verified = _amount_tail(alternate[label.end():]) if label else []
                if len(verified) == 1 and not verified[0][1]:
                    field = _field(name, format_amount(verified[0][0]), CONF_NEXT_LINE, line)
                    field.method = line.alternate.method
                    field.ocr_confidence = line.alternate.confidence
                    field.review_reasons.append("montant_lu_en_seconde_lecture")
                    return field, False
                word = line.alternate.amount_word
                if (word is not None and word.field == name and word.confidence is not None
                        and re.fullmatch(r"[0-9]", word.text)):
                    field = _field(name, word.text, CONF_INFERRED, line)
                    field.method = word.method
                    field.ocr_confidence = word.confidence
                    field.review_reasons.append("montant_lu_en_ocr_recadre")
                    return field, False
            if i + 1 < len(lines) and lines[i + 1].page == line.page:
                next_line = lines[i + 1]
                if _CRITICAL_LABEL.search(next_line.low):
                    continue
                nxt = _amounts(next_line.norm)
                if len(nxt) == 1:
                    return _field(name, format_amount(nxt[0][0]), CONF_NEXT_LINE, next_line), nxt[0][1]
    return None, False


def _conflicting_amount(name: str, lines: list[_Line], expected: str) -> bool:
    """Une autre ligne porte la meme etiquette forte (« net a payer »...) et une autre valeur."""
    for rx in _AMOUNT_LABEL_RE[name][:4 if name == "montant_ttc" else 2]:
        for line in lines:
            tail = _after(rx, line)
            if tail is None or (name == "montant_ttc" and re.search(r"\bht\b", line.low)):
                continue
            found = _amount_tail(tail)
            if len(found) == 1 and format_amount(found[0][0]) != expected:
                return True
    return False


_IN_WORDS = re.compile(r"\barretee?s?\b|\bla somme de\b|\ben (?:toutes )?lettres\b")


def _words_disagree(lines: list[_Line], expected: str) -> bool:
    """Le montant « arrete a la somme de ... » en toutes lettres contredit le montant en chiffres."""
    for i, line in enumerate(lines):
        mention = _IN_WORDS.search(line.low)
        if mention is None:
            continue
        following = lines[i + 1].norm if i + 1 < len(lines) and lines[i + 1].page == line.page else ""
        written = worded_numbers(line.norm[mention.start():] + " " + following)
        if written and format_amount(written[0][2]) != expected:
            return True
    return False


def _labeled_date(name: str, lines: list[_Line]) -> ExtractedField | None:
    for rx in _DATE_LABEL_RE[name]:
        for i, line in enumerate(lines):
            m = rx.search(line.low)
            if m is None:
                continue
            tail = line.norm[m.end():]
            if name == "date_document":
                if _OTHER_DATE_LABELS.search(line.low[:m.start()]):
                    continue  # « Echeance : ... date ... » : pas la date du document
                other = _OTHER_DATE_LABELS.search(tail.lower())
                tail = tail[:other.start()] if other else tail
            found = _dates(tail)
            if found:
                return _field(name, found[0].isoformat(), CONF_SAME_LINE, line)
            if _DATE_LIKE.search(tail):
                continue  # une date est écrite ici mais illisible : ne pas en prendre une autre
            if i + 1 < len(lines):
                next_line = lines[i + 1]
                if next_line.page == line.page and not _OTHER_DATE_LABELS.search(next_line.low):
                    dates = _dates(next_line.norm)
                    if len(dates) == 1:
                        return _field(name, dates[0].isoformat(), CONF_NEXT_LINE, next_line)
    return None


def _conflicting_labeled_date(name: str, lines: list[_Line], expected: str) -> bool:
    labels = _DATE_LABEL_RE[name]
    if name == "date_document":
        labels = labels[:3]  # Écarte les mentions génériques dans le corps du document.
    for line in lines:
        reading = _labeled_date(name, [line])
        if reading and reading.value != expected and any(label.search(line.low) for label in labels):
            return True
    return False


def _number(kind: str, lines: list[_Line]) -> ExtractedField | None:
    words = re.compile(KIND_NUMBER_WORDS.get(kind, r"$^"))
    candidates: list[tuple[int, int, _Line, str]] = []
    for i, line in enumerate(lines):
        if _NUMBER_EXCLUDE.search(line.low):
            continue
        m = _NUMBER_RE.search(line.norm)
        if m is None:
            continue
        value = m.group(1).rstrip(".-/")
        if not any(c.isdigit() for c in value) or _dates(value):
            continue
        rank = 0 if words.search(line.low) else 1
        candidates.append((rank, i, line, value))
    if not candidates:
        return None
    rank, _, line, value = min(candidates, key=lambda c: (c[0], c[1]))
    return _field("numero", value, CONF_SAME_LINE if rank == 0 else CONF_NEXT_LINE, line)


def _first_match(rx: re.Pattern[str], name: str, lines: list[_Line]) -> ExtractedField | None:
    for line in lines:
        m = rx.search(line.norm)
        if m:
            return _field(name, m.group(1).upper().rstrip(".-/"), CONF_SAME_LINE, line)
    return None


def _currency(lines: list[_Line]) -> ExtractedField | None:
    counts: Counter[str] = Counter()
    where: dict[str, _Line] = {}
    for line in lines:
        for rx, code in _CURRENCY_RE:
            if rx.search(line.norm):
                counts[code] += 1
                where.setdefault(code, line)
    if not counts:
        return None
    (code, n), *rest = counts.most_common()
    conf = CONF_SAME_LINE if not rest else CONF_INFERRED
    return _field("devise", code, conf, where[code])


# --- controles -----------------------------------------------------------------------

COMMERCIAL = frozenset({"facture", "devis", "bon_de_commande", "contrat"})
REQUIRED: dict[str, tuple[str, ...]] = {
    "facture": ("numero", "date_document", "montant_ttc"),
    "devis": ("numero", "montant_ttc"),
    "bon_de_commande": ("numero", "date_document"),
    "dao": ("numero", "date_limite_depot"),
    "contrat": ("date_document",),
    "releve_bancaire": (),
}


def _checks(fields: dict[str, ExtractedField]) -> list[AnalysisCheck]:
    checks: list[AnalysisCheck] = []
    ht, tva, ttc = (Decimal(fields[k].value) if k in fields else None
                    for k in ("montant_ht", "tva", "montant_ttc"))
    if ht is not None and tva is not None and ttc is not None:
        gap = abs(ht + tva - ttc)
        checks.append(AnalysisCheck(name="totaux_coherents", ok=gap <= 1,
                                    detail=f"HT + TVA - TTC = {format_amount(ht + tva - ttc)}"))
    if ht is not None and tva is not None and ht > 0:
        rate = (tva / ht * 100).quantize(Decimal("0.1"))
        checks.append(AnalysisCheck(name="taux_tva", ok=Decimal(0) <= rate <= Decimal(30),
                                    detail=f"{rate} %"))
    if "date_document" in fields and "date_echeance" in fields:
        issued, due = fields["date_document"].value, fields["date_echeance"].value
        checks.append(AnalysisCheck(name="echeance_apres_document", ok=due >= issued,
                                    detail=f"{issued} -> {due}"))
    return checks


def _alternate_value(name: str, check: OcrLineCheck, source: _Line) -> str | None:
    page = OcrPage(number=source.page, text=check.text, method="tesseract")
    line = _Line(page, check.text)
    if name in DATE_LABELS:
        reading = _labeled_date(name, [line])
        values = _dates(line.norm)
        return reading.value if reading else values[0].isoformat() if len(values) == 1 else None
    reading, ambiguous = _labeled_amount(name, [line])
    if reading:
        return None if ambiguous else reading.value
    amounts = _amounts(line.norm)
    return format_amount(amounts[0][0]) if len(amounts) == 1 and not amounts[0][1] else None


# « 2O26 », « 12345678OA » : lettre lue à la place d'un chiffre.
_MISREAD_ID = re.compile(r"\d[OoIl|]")


def _doubtful_identifier(field: ExtractedField) -> bool:
    cut = field.name == "numero" and re.search(re.escape(field.value) + r"[-/]\s*$", field.evidence)
    return bool(cut or _MISREAD_ID.search(field.value))


def _field_verification(fields: dict[str, ExtractedField], lines: list[_Line],
                        amounts: dict[str, tuple[ExtractedField | None, bool]]) -> list[str]:
    sources: dict[tuple[int, str], _Line] = {}
    for line in lines:
        sources.setdefault((line.page, _evidence(line)), line)
    reasons: list[str] = []
    for name, field in fields.items():
        if name in amounts and (amounts[name][1] or _conflicting_amount(name, lines, field.value)
                                or (name == "montant_ttc" and _words_disagree(lines, field.value))):
            field.review_reasons.append("montant_ambigu")
        if name in DATE_LABELS and _conflicting_labeled_date(name, lines, field.value):
            field.review_reasons.append("date_contradictoire")
        if name in ("numero", "nif", "rccm") and _doubtful_identifier(field):
            field.review_reasons.append("identifiant_douteux")
        if name == "devise" and field.confidence == CONF_INFERRED:
            field.review_reasons.append("devise_multiple")
        if field.origin == "ocr" and name in _CRITICAL_FIELDS:
            field.review_reasons.append("verification_original_ocr")
            source = sources[(field.page, field.evidence)]
            check = source.alternate
            if check is not None:
                reading = _alternate_value(name, check, source)
                field.alternate_readings.append(FieldReading(
                    value=reading, page=source.page, evidence=check.text[:MAX_EVIDENCE],
                    method=check.method, ocr_confidence=check.confidence,
                ))
                if reading is None:
                    field.review_reasons.append("seconde_lecture_ocr_indeterminee")
                elif reading != field.value:
                    field.review_reasons.append("divergence_ocr")
            else:
                field.review_reasons.append("seconde_lecture_ocr_indisponible")
        reasons.extend(f"{reason}:{name}" for reason in field.review_reasons)
    return reasons


# --- point d'entree -------------------------------------------------------------------

def analyze(result: OcrResult) -> DocumentAnalysis:
    lines = _lines(result)
    kind, kind_conf, signals = classify(lines)
    found: list[ExtractedField | None] = [_number(kind, lines) if kind != "autre" else None]
    found += [_labeled_date(name, lines) for name in DATE_LABELS]
    amounts = {name: _labeled_amount(name, lines) for name in AMOUNT_LABELS}
    found += [f for f, _ in amounts.values()]
    found += [_currency(lines) if any(found[-3:]) else None,
              _first_match(_NIF_RE, "nif", lines), _first_match(_RCCM_RE, "rccm", lines)]
    fields = {f.name: f for f in found if f is not None}
    if kind != "dao":
        fields.pop("date_limite_depot", None)
    if kind not in COMMERCIAL:
        # Un releve, un DAO ou un courrier n'a ni HT, ni TVA, ni TTC : un « total »
        # y designe autre chose (cumul des credits, garantie...). Rien n'est propose.
        for name in (*AMOUNT_LABELS, "devise"):
            fields.pop(name, None)
    checks = _checks(fields)

    reasons: list[str] = []
    if kind == "autre":
        reasons.append("type_non_reconnu")
    reasons += [f"champ_manquant:{name}" for name in REQUIRED.get(kind, ()) if name not in fields]
    reasons += [f"controle_echoue:{c.name}" for c in checks if not c.ok]
    reasons += _field_verification(fields, lines, amounts)
    if any(Decimal(fields[n].value) < 0 for n in AMOUNT_LABELS if n in fields):
        reasons.append("montant_negatif")  # avoir ou extourne : a confirmer
    if any(p.confidence is not None and p.confidence < LOW_OCR_CONFIDENCE for p in result.pages):
        reasons.append("confiance_ocr_faible")
    if any(f.confidence < CONF_SAME_LINE for f in fields.values()):
        reasons.append("champ_a_confiance_reduite")

    order = list(get_args(FieldName))
    return DocumentAnalysis(
        kind=kind, kind_confidence=kind_conf, signals=signals,
        fields=sorted(fields.values(), key=lambda f: order.index(f.name)),
        checks=checks, review_reasons=reasons, extraction=result,
    )
