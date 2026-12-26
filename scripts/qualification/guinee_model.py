"""Compile reviewed demonstration pairs for an isolated Ollama candidate.

python scripts/qualification/guinee_model.py pairs.json candidate.Modelfile
No network, no inference, no installation and no weight changes.
"""

import json
import re
import sys
import unicodedata
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parents[2] / "models" / "guinee" / "Modelfile"
LANGUAGES = {"sus", "emk", "fuf"}


def clean(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 160:
        raise ValueError("invalid text")
    if any(unicodedata.category(c)[0] == "C" or c in '<>\\#"\u2028\u2029' for c in value):
        raise ValueError("invalid control character or delimiter")
    return unicodedata.normalize("NFC", value.strip())


def protected(text):
    """Compare ordered literal spans exactly, including internal separators.

    Prefer rejecting a harmless punctuation change to approving an ambiguous
    translation. Keep adjacent tokens together so a number cannot be split
    by inserting prose, or detached from a sign or currency.
    """
    spans = []
    end = None
    for match in re.finditer(r"\S+", text):
        token = match.group()
        literal = (
            any(c.isnumeric() or unicodedata.category(c) == "Sc" for c in token)
            or re.search(r"[A-Z]{2,}|(?i:gnf)|[_@]", token)
            or not any(c.isalpha() for c in token)
            or token.endswith(("-", "+", "−", "/", "–"))
        )
        if literal:
            if end is None:
                spans.append(token)
            else:
                spans[-1] += text[end:match.end()]
            end = match.end()
        else:
            end = None
    return spans


def compile_model(rows):
    if not isinstance(rows, list) or not 3 <= len(rows) <= 6:
        raise ValueError("expected three to six short parallel examples")
    output = [TEMPLATE.read_text(encoding="utf-8").rstrip()]
    seen = set()
    for row in rows:
        lang = row["language"]
        if lang not in LANGUAGES or row["split"] != "train" or row["rights_cleared"] is not True:
            raise ValueError("unapproved scope")
        reviewers = row["approved_by"]
        if (not isinstance(reviewers, list) or len(reviewers) != 2
                or any(not isinstance(x, str) or not re.fullmatch(r"[a-z0-9_-]{3,48}", x)
                       for x in reviewers) or reviewers[0] == reviewers[1]):
            raise ValueError("two independent reviewer IDs required")
        source, target = clean(row["fr"]), clean(row["translation"])
        key = lang, source.casefold()
        if key in seen or source.casefold() == target.casefold() or protected(source) != protected(target):
            raise ValueError("duplicate or inconsistent pair")
        seen.add(key)
        request = json.dumps(dict(source="fr", cible=lang, texte=source), ensure_ascii=False)
        output.extend([f"MESSAGE user {request}", f"MESSAGE assistant {target}"])
    if {lang for lang, _ in seen} != LANGUAGES:
        raise ValueError("missing language")
    return "\n".join(output) + "\n"


if __name__ == "__main__":
    pairs = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    model = compile_model(pairs)
    with Path(sys.argv[2]).open("x", encoding="utf-8") as file:
        file.write(model)
