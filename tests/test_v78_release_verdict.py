from scripts.v77_report import MODELS, exit_status, generation_review


def test_full_campaign_refusal_and_individual_stage_exit():
    report = dict(requested_checks="PASS", technical="NO-GO", stage="all")
    assert exit_status(report) == 1
    assert exit_status(dict(report, stage="integration")) == 0
    assert exit_status(dict(report, technical="GO")) == 0
    assert exit_status(dict(report, technical="GO", requested_checks="BLOCKED")) == 1


def test_no_automatic_acceptance_of_historical_corpus():
    models = {name: dict(expected=100, passed=100) for name in MODELS[:-1]}
    assert generation_review(models, True)["status"] == "BLOCKED"
    models[MODELS[-1]] = dict(expected=20, passed=20)
    assert generation_review(models, False) == {"status": "BLOCKED"}
    assert generation_review(models, True)["status"] == "REVIEW_REQUIRED"
    models[MODELS[0]]["passed"] = 0
    result = generation_review(models, True)
    assert result["status"] == "ERRORS_FOUND"
    assert result["incorrect_by_model"][MODELS[0]] == 100
    assert MODELS[-1] not in result["incorrect_by_model"]
