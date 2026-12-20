"""Upstream failures are classified without exposing backend payloads."""
import httpx
import pytest
from gateway.rag.embed import EmbeddingUnavailable, OllamaEmbedder


@pytest.mark.parametrize("status", [429, 500, 503])
def test_upstream_http_errors_are_classified(status):
    transport = httpx.MockTransport(lambda request: httpx.Response(status, text="internal details"))
    embedder = OllamaEmbedder("http://localhost", "bge-m3", 2, transport=transport)
    try:
        with pytest.raises(EmbeddingUnavailable, match="embedding upstream unavailable"):
            embedder.embed(["facture"])
    finally:
        embedder.close()
