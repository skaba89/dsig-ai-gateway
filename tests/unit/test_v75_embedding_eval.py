"""Offline test of embedding metrics, not real BGE-M3 quality."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "qualification"))
import v75_embedding_eval as eval_  # noqa: E402
from v7_model_store import Refused  # noqa: E402


def test_identical_vectors_rank_expected_documents():
    vectors = [[float(i == j) for j in range(1024)] for i in range(5)]
    assert eval_.rank(eval_.normalized_vectors({"embeddings": vectors * 2}, 10)) == list(range(5))


@pytest.mark.parametrize("vector", [[0.0] * 1024, [1.0], [True] * 1024])
def test_bad_vector_rejected(vector):
    with pytest.raises(Refused):
        eval_.normalized_vectors({"embeddings": [vector]}, 1)
