"""Regression coverage for bounded indexing of French documents."""
import pytest
from gateway.contracts import OcrPage, OcrResult
from gateway.rag import chunk


@pytest.mark.parametrize("size,overlap", [(1, 0), (12, 0), (12, 11), (20, 4)])
def test_chunk_limits_and_coverage(size, overlap):
    text = "Facture\n" + "A" * 51 + "\nMontant GNF"
    doc = OcrResult(mime_type="text/plain", pages=[OcrPage(number=1, text=text, method="text_layer")])
    pieces = chunk(doc, size=size, overlap=overlap)
    assert pieces and all(0 < len(c.content) <= size for c in pieces)
    assert [c.ordinal for c in pieces] == list(range(len(pieces)))
    assert all(c.page == 1 for c in pieces)
    if overlap == 0:
        assert "".join(c.content for c in pieces).replace(" ", "") == text.replace("\n", "").replace(" ", "")
