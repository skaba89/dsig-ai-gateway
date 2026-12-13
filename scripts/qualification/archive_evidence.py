#!/usr/bin/env python3
"""Copie des preuves locales vers le depot PUBLIC, apres expurgation.

  archive_evidence.py state/qualification/run-X [business-X.json ...] --out docs/qualification/evidence

Conserve les mesures ; retire ce qui decrit le VPS : nom d'hote, noyau, processeur,
adresses, URL, inventaire des conteneurs, chemins locaux. Les instantanes complets
(nonreg-*.json, guard-baseline.json) restent dans state/ et ne sont jamais publies,
a l'exception du verdict de non-regression.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

DROP = {"hostname", "kernel", "cpu_model", "ollama_url", "gateway_url", "containers", "baseline", "current"}
PUBLISHED = ("bench.json", "nonreg-verdict.json", "guard-watch.jsonl")
_URL = re.compile(r"https?://[^\s\"'<>]+")
_HOSTISH = re.compile(r"\b(?:\d{1,3}[.-]){3}\d{1,3}\b")
_PATH = re.compile(r"/home/[^\s\"']+")


def redact(x: Any) -> Any:
    if isinstance(x, dict):
        return {k: redact(v) for k, v in x.items() if k not in DROP}
    if isinstance(x, list):
        return [redact(v) for v in x]
    if isinstance(x, str):
        return _PATH.sub("<chemin>", _HOSTISH.sub("<adresse>", _URL.sub("<url>", x)))
    return x


def redact_file(src: Path, dst: Path) -> None:
    text = src.read_text()
    if src.suffix == ".jsonl":
        out = "".join(
            json.dumps(redact(json.loads(x)), ensure_ascii=False) + "\n" for x in text.splitlines() if x
        )
    else:
        out = json.dumps(redact(json.loads(text)), indent=1, ensure_ascii=False) + "\n"
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sources", nargs="+", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    for s in a.sources:
        if s.is_dir():
            if not (s / "bench.json").exists():
                print(f"[IGNORE] {s} : aucun banc, l'IA n'a pas tourne")
                continue
            for name in PUBLISHED:
                if (s / name).exists():
                    redact_file(s / name, a.out / s.name / name)
        else:
            redact_file(s, a.out / s.name)
            log = s.with_name(s.stem + "-guard.jsonl")
            if log.exists():
                redact_file(log, a.out / log.name)
        print(f"[OK] {s}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
