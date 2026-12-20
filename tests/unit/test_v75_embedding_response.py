"""Malformed embedding response regression tests."""
import httpx
import pytest
from gateway.rag.embed import OllamaEmbedder


@pytest.mark.parametrize("body", [[], {}, {"embeddings": [[0, 0]]}])
def test_reject_invalid_embedding_response(body):
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=body))
    embedder = OllamaEmbedder("http://localhost", "bge-m3", 2, transport=transport)
    try:
        with pytest.raises(ValueError):
            embedder.embed(["facture"])
    finally:
        embedder.close()
