from decimal import Decimal

import pytest

from gateway.quality.values import Amount, Problem, parse_amount


@pytest.mark.parametrize("raw", ["10² GNF", "①500 GNF", "1⁰ GNF"])
def test_compatibility_characters_do_not_change_amount(raw):
    result = parse_amount(raw, "GNF")
    assert isinstance(result, Problem)
    assert result.code == "invalid_amount"


def test_exact_large_gnf_amount():
    assert parse_amount("9 007 199 254 740 993 GNF", "GNF") == Amount(Decimal("9007199254740993"), "GNF")
