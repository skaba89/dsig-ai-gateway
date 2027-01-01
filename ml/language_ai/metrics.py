"""Mesures du banc d'essai (L05). Bibliotheque standard uniquement.

Normalisation publiee : NFC, minuscules, espaces reduits, ponctuation retiree pour
WER/CER. Les lettres propres aux langues guineennes (ɓ, ɗ, ŋ, ɲ, ɛ, ɔ...) et les
diacritiques sont CONSERVES : les confondre masquerait de vraies erreurs.
"""
from __future__ import annotations

import array
import re
import sys
import unicodedata
import wave
from collections import Counter
from pathlib import Path

NORMALISATION = "nfc-lower-nopunct-v1"
_NUMBER = re.compile(r"\d+(?:[ \u00a0\u202f]\d{3})*(?:[.,]\d+)?")


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFC", text).lower()
    kept = (" " if unicodedata.category(c)[0] in "PSZC" else c for c in text)
    return " ".join("".join(kept).split())


def _distance(a: list[str] | str, b: list[str] | str) -> int:
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        previous, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            previous, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, previous + (x != y))
    return row[-1]


def wer(reference: str, hypothesis: str) -> float:
    words = normalise(reference).split()
    if not words:
        raise ValueError("empty_reference")
    return _distance(words, normalise(hypothesis).split()) / len(words)


def cer(reference: str, hypothesis: str) -> float:
    chars = normalise(reference)
    if not chars:
        raise ValueError("empty_reference")
    return _distance(chars, normalise(hypothesis)) / len(chars)


def _grams(items: list[str] | str, n: int) -> Counter:
    return Counter(tuple(items[i:i + n]) for i in range(len(items) - n + 1))


def chrf(reference: str, hypothesis: str, word_order: int = 2, beta: float = 2.0) -> float:
    """chrF++ par phrase (caracteres 1-6, mots 1-2, beta 2), de 0 a 100.

    Implementation interne, utile pour comparer deux passages de CE banc ; ne pas la
    comparer a un score publie sans recalcul avec l'outil de reference.
    """
    if not reference.strip():
        raise ValueError("empty_reference")
    scores = []
    for ref, hyp, top in (("".join(reference.split()), "".join(hypothesis.split()), 6),
                          (reference.split(), hypothesis.split(), word_order)):
        for n in range(1, top + 1):
            r, h = _grams(ref, n), _grams(hyp, n)
            if not r and not h:
                continue
            match = sum((r & h).values())
            p, q = match / max(sum(h.values()), 1), match / max(sum(r.values()), 1)
            scores.append((1 + beta**2) * p * q / (beta**2 * p + q) if p + q else 0.0)
    return 100 * sum(scores) / len(scores)


def numbers(text: str) -> Counter:
    """Nombres ecrits en chiffres, separateurs de milliers ignores."""
    return Counter(re.sub(r"[ \u00a0\u202f]", "", m).replace(",", ".") for m in _NUMBER.findall(text))


def critical_errors(source: str, output: str, required: list[str], forbidden: list[str]) -> list[str]:
    """Erreurs bloquantes. ``required``/``forbidden`` viennent d'une reference approuvee."""
    errors = []
    if not output.strip():
        return ["empty_output"]
    if numbers(source) != numbers(output):
        errors.append("numbers_changed")
    if set(re.findall(r"\{[a-z_]+\}", source)) != set(re.findall(r"\{[a-z_]+\}", output)):
        errors.append("placeholders_changed")
    padded = f" {normalise(output)} "
    if any(f" {normalise(term)} " not in padded for term in required):
        errors.append("critical_term_missing")
    if any(f" {normalise(term)} " in padded for term in forbidden):
        errors.append("critical_term_forbidden")
    return errors


def inspect_wav(path: Path, max_seconds: float = 120.0) -> dict:
    """Decode entierement un WAV PCM 16 bits et releve les defauts techniques.

    Ne dit rien de la prononciation, du sens ni du naturel.
    """
    try:
        with wave.open(str(path), "rb") as stream:
            if stream.getsampwidth() != 2:
                return {"errors": ["unsupported_sample_width"]}
            rate, channels, count = stream.getframerate(), stream.getnchannels(), stream.getnframes()
            if not rate or count / rate > max_seconds:
                return {"errors": ["invalid_duration"]}
            raw = stream.readframes(count)
    except (OSError, EOFError, wave.Error):
        return {"errors": ["undecodable_audio"]}
    errors = []
    if len(raw) != count * channels * 2:
        return {"errors": ["truncated_audio"]}
    samples = array.array("h", raw)
    if sys.byteorder == "big":
        samples.byteswap()
    if not samples:
        return {"errors": ["empty_audio"]}
    peak = max(abs(s) for s in samples)
    clipped = sum(abs(s) >= 32767 for s in samples) / len(samples)
    silent = sum(abs(s) < 100 for s in samples) / len(samples)
    if channels != 1:
        errors.append("not_mono")
    if rate < 16_000:
        errors.append("sample_rate_too_low")
    if clipped > 0.001:
        errors.append("clipping")
    if silent > 0.8:
        errors.append("mostly_silent")
    return {"errors": errors, "duration_s": round(count / rate, 3), "sample_rate": rate,
            "peak": round(peak / 32768, 4), "clipped_ratio": round(clipped, 5),
            "silent_ratio": round(silent, 4)}
