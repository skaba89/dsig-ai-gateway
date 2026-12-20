import csv
from pathlib import Path

KIT = Path(__file__).resolve().parents[1] / "docs" / "languages"


def test_language_collection_template():
    with (KIT / "cases.csv").open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        assert reader.fieldnames == [
            "case_id", "language", "split", "scenario_fr", "required_facts_fr",
            "source_text", "reference_answer",
        ]
        rows = list(reader)
    assert len(rows) == len({row["case_id"] for row in rows}) == 80
    assert {row["language"] for row in rows} == {"sus", "emk", "fuf", "fr", "en"}
    baseline = {}
    for row in rows:
        assert None not in row and row["case_id"].startswith(row["language"] + "-")
        assert row["source_text"] == row["reference_answer"] == ""
        assert row["scenario_fr"].strip() and row["required_facts_fr"].strip()
        assert row["split"] in {"calibration", "heldout"}
        assert all(not value.lstrip().startswith(("=", "+", "-", "@")) for value in row.values())
        key = row["case_id"].split("-")[1]
        item = row["split"], row["scenario_fr"], row["required_facts_fr"]
        assert baseline.setdefault(key, item) == item
    assert len(baseline) == len({item[1].casefold() for item in baseline.values()}) == 16
    assert sum(item[0] == "heldout" for item in baseline.values()) == 6


def test_blinded_packet_excludes_reference_and_identity():
    guide = (KIT / "README.md").read_text(encoding="utf-8")
    headers = [block.splitlines()[0] for block in guide.split("```csv\n")[1:]]
    assert headers == [
        "blind_id,language,source_text,answer",
        "blind_id,reviewer_id,sens,faits,naturel,consigne,critique,commentaire",
    ]
