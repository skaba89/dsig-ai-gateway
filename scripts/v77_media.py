"""Offline checks for synthetic media only. No job dispatch or file access."""

import re
from decimal import Decimal

from gateway.contracts.multimodal import SttRequest, SttResult


def preview(request: SttRequest, result: SttResult) -> str:
    """Map a synthetic transcription to a read-only intent. Never execute it."""
    if (
        result.language not in {"fr", "en"}
        or request.language not in {"auto", result.language}
        or not 0 < result.duration_s <= request.max_seconds
        or not 1 <= len(result.segments) <= 8
    ):
        raise ValueError("invalid transcription")
    previous = 0.0
    words = []
    for segment in result.segments:
        if not (
            previous <= segment.start_s < segment.end_s <= result.duration_s
            and 0 < len(segment.text) <= 64
            and segment.text.isprintable()
            and segment.text.strip()
        ):
            raise ValueError("invalid segment")
        words.extend(segment.text.lower().split())
        previous = segment.end_s
    if " ".join(words) != {"fr": "ouvrir aide", "en": "open help"}[result.language]:
        raise ValueError("unknown intent")
    return "help_preview"


def invoice_table(text: str) -> dict[str, Decimal]:
    """Strict synthetic two-column template. Reject unknown or contradictory rows."""
    if len(text) > 512:
        raise ValueError("oversized table")
    rows = [" ".join(row.split()) for row in text.splitlines() if row.strip()]
    if not rows or rows[0] != "ARTICLE GNF" or not 3 <= len(rows) <= 10:
        raise ValueError("invalid table")
    values: dict[str, Decimal] = {}
    for row in rows[1:]:
        match = re.fullmatch(r"(CIMENT|SABLE|FER|TOTAL) ([1-9][0-9]{0,11})", row)
        if not match or match[1] in values or "TOTAL" in values:
            raise ValueError("ambiguous row")
        values[match[1]] = Decimal(match[2])
    if "TOTAL" not in values or values.pop("TOTAL") != sum(values.values()):
        raise ValueError("inconsistent total")
    return values
