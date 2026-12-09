"""Adaptateur Kora Finance (prioritaire, V16).

Cas d'usage : lecture de pièces justificatives (OCR) et détection d'anomalies
de transactions (travail asynchrone ml_anomaly). Toutes les sorties sont des
**aides** : aucune décision de crédit ou de blocage n'est prise par l'IA.

    client = lambda: GatewayClient.from_env(timeout_s=30, max_retries=1)
    ai = KoraFinanceAI(GatewayFeature("kora-finance", client))
    out = ai.read_receipt("facture.pdf", data)
    if not out.ok:
        ...  # saisie manuelle : parcours habituel de Kora
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from ..types import JobView, OcrResult
from . import GatewayFeature, Outcome
from .invoice_review import InvoiceDraft, extract_invoice

MIN_ROWS, MAX_ROWS = 20, 50_000  # bornes du handler ml_anomaly (ml/dsig_ml/handlers.py)


class KoraFinanceAI:
    def __init__(self, feature: GatewayFeature) -> None:
        if feature.app != "kora-finance":
            raise ValueError("GatewayFeature attendu pour kora-finance")
        self.feature = feature

    def read_receipt(self, filename: str, data: bytes) -> Outcome[OcrResult]:
        return self.feature.run("pieces_justificatives", lambda gw: gw.extract(filename, data))

    def draft_invoice(self, filename: str, data: bytes) -> Outcome[InvoiceDraft]:
        """Transforme les champs OCR en brouillon à contrôler, avec traces de page."""
        outcome = self.read_receipt(filename, data)
        if not outcome.ok or outcome.value is None:
            return Outcome(False, None, outcome.reason, outcome.request_id)
        return Outcome(True, extract_invoice(outcome.value, data), outcome.reason, outcome.request_id)

    def submit_anomaly_scan(self, batch_id: str, transactions: Sequence[Mapping[str, float]],
                            contamination: float = 0.02) -> Outcome[str]:
        """Soumet un lot ; renvoie l'identifiant du travail. Rejouable sans doublon (clé = lot)."""
        rows = [dict(t) for t in transactions]
        if not MIN_ROWS <= len(rows) <= MAX_ROWS:
            return Outcome(False, None, "invalid_input")
        if any(not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v)
               for r in rows for v in r.values()):
            return Outcome(False, None, "invalid_input")  # le worker n'accepte que des nombres finis
        payload: dict[str, Any] = {"rows": rows, "contamination": contamination}
        key = f"kora-anomaly-{batch_id}"
        return self.feature.run("anomalies_transactions",
                                lambda gw: gw.submit_job("ml_anomaly", payload, idempotency_key=key)["id"])

    def anomaly_result(self, job_id: str) -> Outcome[JobView]:
        return self.feature.run("anomalies_transactions", lambda gw: gw.job(job_id))
