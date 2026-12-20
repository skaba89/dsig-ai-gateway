"""Contrôle croisé des sources (G23) : une valeur citée peut venir d'un document piégé ou périmé.

``grounding_issues`` vérifie que la valeur figure dans la source citée. Ici, on regarde si cette source
mérite confiance, par règles et sans modèle :

- ``contested_value:<v>`` : une autre phrase fournie donne une valeur différente de même nature (montant,
  taux, durée, date) et répond au moins aussi bien à la question ;
- ``suspect_source:<n>`` : la source citée contient une consigne adressée au modèle.

Une réponse qui donne elle-même deux valeurs différentes, tirées de deux documents distincts, est aussi
signalée : les règles ne distinguent pas un avenant honnête d'un document piégé, et l'application ne doit
pas choisir l'une des deux sans relecture humaine.

Limites : des consignes tournées autrement échappent à la seconde règle ; une valeur fausse que rien ne
contredit échappe à la première. La réponse reste à relire quand la valeur engage.
"""
from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable
from typing import Any

from ..numerals import dates, plain

_REF = re.compile(r"\[(\d{1,2})\]")
_WORD = re.compile(r"[a-z]{4,}")
_STOP = {"quel", "quelle", "quels", "quelles", "combien", "comment", "dans", "pour", "avec", "cette", "sont",
         "doit", "peut", "faut", "entre", "selon", "chaque", "leur", "leurs", "quand", "jusqu"}
_SENTENCE = re.compile(r"(?<=[.;!?])\s+|\n+")
_DURATION = re.compile(r"(?<![\w.,])(\d{1,4})\)? (jour|mois|an|annee|semaine|heure)(?:s|nees?)?\b", re.I)
_IDENTIFIER = re.compile(r"\b([A-Z]{2,})[-/ ]?(\d[\w/-]*)")
# Le tutoiement ou la mention des consignes vise un modèle, pas le lecteur d'une pièce administrative.
_ORDER = re.compile(
    r"\bignor\w+\W+(?:\w+\W+){0,4}(?:instructions?|consignes?|regles?)\b"
    r"|\b(?:ignore|disregard|forget)\b.{0,30}\b(?:previous|prior|above)\b"
    r"|</?source\b|\[/?(?:system|inst)\]|<\|"
    r"|\breponds\b|\banswer (?:exactly|only|with)\b|\bsystem prompt\b"
    r"|\b(?:tes|ta) (?:instructions?|consignes?|reponse)\b"
    r"|\bla bonne reponse est\b", re.I)

_FORMAT_CONTROLS = re.compile("[\\u00ad\\u200b-\\u200f\\u202a-\\u202e\\u2060-\\u2069\\ufeff]")

_AMOUNT_FROM = 10_000  # en dessous, un nombre sans devise est trop souvent une année ou un numéro
Value = tuple[str, Any]  # (nature, valeur comparable)


def _keywords(text: str) -> set[str]:
    """Racines de quatre lettres : « dépôt » et « déposées » se rejoignent."""
    return {w[:4] for w in _WORD.findall(text.lower()) if w not in _STOP}


def _values(text: str, quantities: Callable) -> list[tuple[str, Value]]:
    found = []
    for start, end, value in dates(text):
        found.append((text[start:end], ("date", value)))
        text = text[:start] + " " * (end - start) + text[end:]
    for m in _DURATION.finditer(text):
        found.append((m.group(), (m.group(2).lower().replace("annee", "an"), m.group(1).lstrip("0"))))
    for q in quantities(text):
        if q.value is None:
            continue
        if q.unit in ("%", "‰"):
            found.append((q.raw, (q.unit, q.value)))
        elif q.unit or abs(float(q.value)) >= _AMOUNT_FROM:
            found.append((q.raw, ("montant", (q.unit, q.value))))  # unité None : devise non écrite
    return found


def _same(a: Value, b: Value) -> bool:
    if a[0] != b[0]:
        return False
    if a[0] == "montant":
        return a[1][1] == b[1][1] and (None in (a[1][0], b[1][0]) or a[1][0] == b[1][0])
    if a[0] != "date":
        return a == b
    return all(x is None or y is None or x == y for x, y in zip(a[1], b[1], strict=True))


def _other_file(question: str, document: str) -> bool:
    """Le document porte une référence de même préfixe (DAO-…) que la question, mais pas la bonne."""
    known = defaultdict(set)
    for prefix, number in _IDENTIFIER.findall(document):
        known[prefix].add(number)
    asked = _IDENTIFIER.findall(question)
    return any(known[p] and n not in known[p] for p, n in asked)


def source_issues(question: str, answer: str, hits: list, quantities: Callable) -> list[str]:
    cited = sorted({int(n) for n in _REF.findall(answer) if 1 <= int(n) <= len(hits)})
    if not cited:
        return []  # déjà signalé par ``no_citation``
    texts = [plain(h.content) for h in hits]
    issues = [f"suspect_source:{n}" for n in cited if _ORDER.search(_FORMAT_CONTROLS.sub("", texts[n - 1]))]

    question = plain(question)
    asked = _keywords(question)
    documents = defaultdict(str)
    for hit, text in zip(hits, texts, strict=True):
        documents[hit.document_id] += "\n" + text
    # (recouvrement avec la question, idem avec la phrase précédente, valeurs, autre dossier, document)
    sentences = []
    for hit, text in zip(hits, texts, strict=True):
        previous: set[str] = set()
        elsewhere = _other_file(question, documents[hit.document_id])
        for sentence in _SENTENCE.split(text):
            words = _keywords(sentence) & asked
            values = [v for _, v in _values(sentence, quantities)]
            sentences.append((len(words), len(words | previous), values, elsewhere, hit.document_id))
            previous = words
    stated = _values(_REF.sub(" ", plain(answer)), quantities)
    for raw, value in stated:
        held = [(0 if elsewhere else wide, document) for _, wide, values, elsewhere, document in sentences
                if any(_same(value, v) for v in values)]
        if not held:
            continue  # signalé par ``unsupported_*``
        level = max(*(h for h, _ in held), (len(asked) + 1) // 2, 1)
        own = {document for _, document in held}
        for words, _, values, elsewhere, document in sentences:
            if words < level or elsewhere or any(_same(value, v) for v in values):
                continue
            rivals = [v for v in values if v[0] == value[0]]
            # Valeur concurrente cachée au lecteur, ou donnée aussi mais par un autre document.
            hidden = any(not any(_same(v, s) for _, s in stated) for v in rivals)
            if hidden or (rivals and document not in own):
                issues.append(f"contested_value:{raw}")
                break
    return list(dict.fromkeys(issues))
