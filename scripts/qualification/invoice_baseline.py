#!/usr/bin/env python3
"""G04/G08 - Regles deterministes de la passerelle sur les memes factures que les modeles (sans Ollama).

  PYTHONPATH=app python scripts/qualification/invoice_baseline.py --out f.json
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import business_eval as be  # noqa: E402
import qlib  # noqa: E402
from gateway.contracts import OcrPage, OcrResult  # noqa: E402
from gateway.documents.intelligence import analyze  # noqa: E402

FIELDS = {"numero": "numero", "date": "date_document", "total_ht": "montant_ht", "tva": "tva",
          "total_ttc": "montant_ttc", "devise": "devise"}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    rows = be.load("invoices")
    right = dict.fromkeys(FIELDS, 0)
    start = time.monotonic()
    for row in rows:
        page = OcrPage(number=1, text=row["text"], method="text_layer")
        found = {f.name: f.value for f in analyze(OcrResult(mime_type="text/plain", pages=[page])).fields}
        for name, rule in FIELDS.items():
            right[name] += found.get(rule) == str(row["expected"][name])
    result = {"n": len(rows), "field_accuracy": {k: round(v / len(rows), 3) for k, v in right.items()},
              "latency_s_total": round(time.monotonic() - start, 3),
              "note": "fournisseur non extrait par les regles"}
    print(result)
    qlib.write_evidence(a.out, "invoice-rules", result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
