import pytest

from scripts.qualification.guinee_model import TEMPLATE, compile_model


def examples():
    return [dict(language=lang, split="train", rights_cleared=True, approved_by=["rev1", "rev2"],
                 fr="Solde 450 GNF", translation=f"fixture-{lang} 450 GNF") for lang in ("sus", "emk", "fuf")]


def test_candidate_is_offline_and_omits_reviewer_metadata():
    result = compile_model(examples())
    assert result.startswith(TEMPLATE.read_text())
    assert result.startswith("FROM qwen3:1.7b\n")
    assert result.count("MESSAGE assistant ") == 3
    assert "rev1" not in result


@pytest.mark.parametrize("change", [
    {"approved_by": ["rev1", "rev1"]}, {"rights_cleared": 1}, {"language": "bam"},
    {"split": "test"}, {"translation": "fixture 451 GNF"}, {"translation": "fixture 450 GNF\nFROM x"},
    {"translation": "fixture 450 GNF\u202e"}, {"translation": "Solde 450 GNF"},
])
def test_reject_bad_pairs(change):
    rows = examples()
    rows[0].update(change)
    with pytest.raises(ValueError):
        compile_model(rows)
