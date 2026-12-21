"""Small synthetic French retrieval benchmark, separate from generation accuracy."""
from __future__ import annotations

import math
import time
from typing import Any

from v7_model_store import require

MODEL = "bge-m3:latest"
DIMENSIONS = 1024
DOCUMENTS = (
    "Le dossier scolaire doit contenir le bulletin et le certificat de scolarité.",
    "La livraison du minerai est prévue par camion vers le port.",
    "Le fournisseur doit joindre une garantie bancaire à son offre.",
    "Le stock de riz doit être inventorié à la clôture du magasin.",
    "Le règlement de la facture intervient après validation comptable.",
)
QUESTIONS = (
    "Quels justificatifs sont nécessaires pour inscrire un élève ?",
    "Comment transporter la production minière jusqu'au terminal maritime ?",
    "Quelle sûreté financière faut-il fournir pour soumissionner ?",
    "Comment contrôler les marchandises restantes en fin de journée ?",
    "Quand payer la note du prestataire ?",
)


def normalized_vectors(body: dict[str, Any], count: int) -> list[list[float]]:
    vectors = body.get("embeddings")
    require(isinstance(vectors, list) and len(vectors) == count, "embedding_count_mismatch")
    result = []
    for vector in vectors:
        require(isinstance(vector, list) and len(vector) == DIMENSIONS, "embedding_dimension_mismatch")
        require(all(type(x) in (float, int) and math.isfinite(x) for x in vector), "invalid_embedding")
        norm = math.hypot(*vector)
        require(math.isfinite(norm) and norm > 0, "invalid_embedding_norm")
        result.append([x / norm for x in vector])
    return result


def rankings(vectors: list[list[float]]) -> list[tuple[int, int, bool]]:
    """Historical winner and conservative one-based rank of each gold document."""
    documents, queries = vectors[:len(DOCUMENTS)], vectors[len(DOCUMENTS):]
    require(len(documents) == len(DOCUMENTS) and len(queries) == len(QUESTIONS), "invalid_retrieval_corpus")
    result = []
    for expected, query in enumerate(queries):
        scores = [sum(a*b for a,b in zip(query, doc, strict=True)) for doc in documents]
        gold = scores[expected]
        winner = max(range(len(scores)), key=scores.__getitem__)
        result.append((winner, sum(score >= gold for score in scores), scores.count(gold) > 1))
    return result


def rank(vectors: list[list[float]]) -> list[int]:
    return [winner for winner, _, _ in rankings(vectors)]


def evaluate(api: Any, repeat: int) -> dict[str, Any]:
    cases = []
    ranks: list[int] = []
    tied_queries = 0
    warm_seconds = 0.0
    times = []
    for iteration in range(repeat + 1):
        start = time.monotonic()
        body = api.embedding(MODEL, list(DOCUMENTS + QUESTIONS))
        vectors = normalized_vectors(body, len(DOCUMENTS) + len(QUESTIONS))
        elapsed = time.monotonic() - start
        times.append(round(elapsed, 6))
        if iteration:
            warm_seconds += elapsed
        for expected, (retrieved, position, tied) in enumerate(rankings(vectors)):
            ranks.append(position)
            tied_queries += int(tied)
            cases.append({"iteration": iteration, "query": expected, "retrieved": retrieved,
                          "correct": expected == retrieved})
    passed = sum(case["correct"] for case in cases)
    return {
        "status": "PASS",
        "task": "embedding_retrieval",
        "dimensions": DIMENSIONS,
        "cold_batch_s": times[0],
        "warm_batches_s": times[1:],
        "mrr": math.fsum(1 / position for position in ranks) / len(ranks),
        "tied_queries": tied_queries,
        "warm_embeddings_per_s": (
            repeat * (len(DOCUMENTS) + len(QUESTIONS)) / warm_seconds if warm_seconds > 0 else None
        ),
        **{f"recall_at_{k}": sum(position <= k for position in ranks) / len(ranks) for k in (1, 3, 5)},
        "accuracy": {"expected": len(cases), "executed": len(cases), "passed": passed,
                     "errors": 0, "incorrect": len(cases) - passed, "not_executed": 0,
                     "accuracy_all_cases": passed / len(cases)},
        "semantic_gate": "PASS" if passed == len(cases) else "FAIL",
        "cases": cases,
    }
