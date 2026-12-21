"""Offline evaluation only. Gold labels come from the independent reviewer."""
from dataclasses import dataclass

from gateway.quality.school_balance import calculate_school_balance


@dataclass(frozen=True)
class Source:
    app: str
    tenant: str
    document: str
    revision: str


def evaluate(
    app: str,
    tenant: str,
    authorized: set[Source],
    relevant: set[Source],
    hits: list[Source],
    citations: list[Source],
    *,
    refused: bool,
) -> dict[str, float]:
    """Score one annotated retrieval. A cross-scope hit invalidates the run."""
    if not app.strip() or not tenant.strip() or not relevant <= authorized:
        raise ValueError("invalid scope or annotation")
    if any(
        (s.app, s.tenant) != (app, tenant) or not s.document.strip() or not s.revision.strip()
        for s in authorized
    ):
        raise ValueError("invalid source scope")
    if not set(hits + citations) <= authorized:
        raise ValueError("unauthorized result")
    if len(set(hits)) != len(hits) or len(set(citations)) != len(citations):
        raise ValueError("duplicate result")
    if not relevant:
        return {"correct_refusal": float(refused and not citations)}
    ranks = [i for i, hit in enumerate(hits[:5], 1) if hit in relevant]
    return {
        "recall_at_3": len(relevant.intersection(hits[:3])) / len(relevant),
        "recall_at_5": len(ranks) / len(relevant),
        "reciprocal_rank_at_5": 1 / ranks[0] if ranks else 0.0,
        "citation_precision": (
            len(relevant.intersection(hits[:5], citations)) / len(citations)
            if citations and not refused else 0.0
        ),
    }


def demo_balance(school: str, invoice: Source, grants: set[Source]) -> str:
    """Synthetic backend fixture. Never consume a generated amount."""
    ledger = {
        Source("gestion-scolaire-pro", "A", "invoice", "2"): ("900000", "250000"),
        Source("gestion-scolaire-pro", "B", "invoice", "2"): ("700000", "600000"),
    }
    if invoice.tenant != school or invoice not in grants or invoice not in ledger:
        raise PermissionError("access denied")
    total, paid = ledger[invoice]
    return calculate_school_balance(
        montant_total=total, montant_paye=paid, devise="GNF"
    ).montant_restant
