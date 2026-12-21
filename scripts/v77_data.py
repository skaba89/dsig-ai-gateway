"""Offline recovery drill and categorical drift on the synthetic language panel."""

import csv
import hashlib
import io
import json
import tempfile
import time
from collections import Counter
from pathlib import Path

PANEL = Path(__file__).resolve().parents[1] / "docs/languages/cases.csv"
LANGUAGES = ("emk", "en", "fr", "fuf", "sus")


def distribution(data: bytes) -> Counter[tuple[str, str]]:
    counts: Counter[tuple[str, str]] = Counter()
    seen = set()
    for row in csv.DictReader(io.StringIO(data.decode("utf8")), strict=True):
        key = row["case_id"]
        lang, split = row["language"], row["split"]
        if lang not in LANGUAGES or split not in ("calibration", "heldout"):
            raise ValueError("unknown cohort")
        if not key.startswith(lang + "-") or key in seen or None in row or None in row.values():
            raise ValueError("invalid record")
        seen.add(key)
        counts[lang, split] += 1
    if not seen:
        raise ValueError("empty panel")
    return counts


def drift(data: bytes) -> float:
    """Total variation from the approved design, including missing cohorts."""
    counts = distribution(data)
    total = counts.total()
    return sum(
        abs(counts[lang, split] / total - expected / 80)
        for lang in LANGUAGES
        for split, expected in (("calibration", 10), ("heldout", 6))
    ) / 2


def restore(snapshot: bytes, trusted_digest: str, target: Path) -> None:
    if hashlib.sha256(snapshot).hexdigest() != trusted_digest:
        raise ValueError("checksum mismatch")
    distribution(snapshot)
    with target.open("xb") as stream:
        stream.write(snapshot)
    if hashlib.sha256(target.read_bytes()).hexdigest() != trusted_digest:
        raise ValueError("restored bytes mismatch")


def drill() -> dict[str, object]:
    source = PANEL.read_bytes()
    digest = hashlib.sha256(source).hexdigest()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        backup, target = root / "snapshot", root / "restored"
        backup.write_bytes(source)
        started = time.monotonic_ns()
        restore(backup.read_bytes(), digest, target)
        elapsed = time.monotonic_ns() - started
        recovered = target.read_bytes()
        distance = drift(recovered)
        counts = distribution(recovered)
        return {
            "source": "synthetic-language-panel-v1",
            "source_sha256": digest,
            "records": counts.total(),
            "total_variation": distance,
            "restore_ns": elapsed,
            "panel": "PASS" if distance == 0 and counts.total() == 80 else "FAIL",
            "human_review": "NOT_EXECUTED",
            "vps_restore": "NOT_EXECUTED",
        }


if __name__ == "__main__":
    report = drill()
    print(json.dumps(report, sort_keys=True))
    raise SystemExit(int(report["panel"] != "PASS"))
