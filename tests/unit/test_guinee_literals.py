import pytest

from scripts.qualification.guinee_model import compile_model, protected


@pytest.mark.parametrize(("original", "altered"), [
    ("-450 GNF", "450 GNF"), ("− 450 GNF", "+ 450 GNF"), ("+42", "42"),
    ("(450)", "450"), ("1 200 GNF", "1 et 200 GNF"), ("12,50", "12.50"),
    ("12,50", "12 50"), ("12 %", "12"), ("12/01/2026", "01/12/2026"),
    ("2026-03-15", "2026/03/15"), ("12 / 02 / 2026", "12 02 2026"),
    ("AB-12 cd-35", "cd-35 AB-12"), ("a-001x", "b-001x"),
    ("REF_7/A", "REF_7/B"), ("12 puis 15", "15 puis 12"),
    ("GNF 10", "10 GNF"), ("10 GNF", "10 GNF 10 GNF"),
    ("٤٥٠", "٤٥١"), ("CHF", "USD"),
])
def test_literal_changes_block_compilation(original, altered):
    rows = [dict(language=lang, split="train", rights_cleared=True, approved_by=["rev1", "rev2"],
                 fr=f"Solde {original}", translation=f"fixture-{lang} {original}") for lang in ("sus", "emk", "fuf")]
    assert compile_model(rows).count("MESSAGE assistant ") == 3
    rows[0]["translation"] = f"fixture-sus {altered}"
    with pytest.raises(ValueError, match="inconsistent pair"):
        compile_model(rows)


def test_literal_order_across_translated_words():
    assert protected("Référence a-01 le 01/02/2026 solde − 1 200,50 GNF") == [
        "a-01", "01/02/2026", "− 1 200,50 GNF",
    ]
