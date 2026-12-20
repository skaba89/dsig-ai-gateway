"""Embedding transport contract; mocked HTTP, not semantic qualification."""
import httpx
import pytest

from gateway.rag.embed import OllamaEmbedder


@pytest.mark.parametrize("vectors", [[], [[1.0, 2.0], [1.0, 2.0]], [[1.0]], [[True, 2.0]], [["1", 2.0]]])
def test_invalid_embedding_batch(vectors):
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"embeddings": vectors}))
    embedder = OllamaEmbedder("http://localhost", "bge-m3", 2, transport=transport)
    try:
        with pytest.raises(ValueError):
            embedder.embed(["facture"])
    finally:
        embedder.close()


def test_valid_embedding_batch():
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"embeddings": [[1.0, 2.0]]}))
    embedder = OllamaEmbedder("http://localhost", "bge-m3", 2, transport=transport)
    try:
        assert embedder.embed(["facture"]) == [[1.0, 2.0]]
    finally:
        embedder.close()
