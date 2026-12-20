from gateway.rag import Hit, grounding_issues


def test_separate_sources_cannot_form_one_price():
    hits = [Hit("a", "1", 1, "Budget 12", 1.0), Hit("b", "2", 1, "500 GNF", 1.0)]
    issues = grounding_issues("Prix 12 500 GNF [1] [2]", hits)
    assert any(issue.startswith("unsupported_number:") for issue in issues)
    assert grounding_issues("Prix 500 GNF [2]", hits) == []
