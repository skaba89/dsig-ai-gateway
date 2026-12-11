"""V31 Business Quality Engine : valeurs, politiques, décisions (sans service externe)."""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from gateway.contracts import OcrResult
from gateway.contracts.documents import OcrLineCheck, OcrPage
from gateway.documents.intelligence import analyze
from gateway.quality import (
    APPROVER_ROLE,
    Candidate,
    MemoryQualityHistory,
    Problem,
    QualityConflict,
    QualityPolicy,
    QualityRefused,
    decide,
    evaluate,
    from_analysis,
    get_policy,
    load_policies,
    parse_amount,
    parse_date,
)
from gateway.quality.policy import _POLICIES
from gateway.workflows import AuditUnavailable
from pydantic import ValidationError

TODAY = date(2026, 12, 9)


def ev(policy, cands, *, subject="doc-1", **kw):
    return evaluate(policy, cands, subject=subject, **kw)
KORA = get_policy("kora-finance.invoice")
DAO = get_policy("guinea-tender.dao")
ROLES = frozenset({APPROVER_ROLE})


def c(field, raw, conf=90, origin="rule", page=1):
    return Candidate(field, raw, conf, origin, page, f"{field} : {raw}")


def invoice(**over):
    base = {"numero": "FAC-2026-118", "date_document": "02/12/2026", "devise": "GNF",
            "montant_ht": "1 250 000", "tva": "225 000", "montant_ttc": "1 475 000 GNF"}
    base.update(over)
    return [c(k, v) for k, v in base.items() if v is not None]


def codes(report):
    return sorted(i.code for i in report.issues)


# --- valeurs -------------------------------------------------------------------

@pytest.mark.parametrize(("raw", "currency", "expected"), [
    ("1 500 000", "GNF", Decimal(1500000)),
    ("1.500.000", "GNF", Decimal(1500000)),
    ("1,500", "GNF", Decimal(1500)),            # GNF sans décimales : milliers
    ("1 500,00 GNF", "GNF", Decimal(1500)),     # centimes nuls tolérés
    ("1 500,00 FG", "GNF", Decimal(1500)),      # alias guinéen
    ("12 000 FCFA", None, Decimal(12000)),
    ("1,50", "EUR", Decimal("1.50")),
    ("1.500,00", "EUR", Decimal("1500.00")),
    ("1,500.00", "USD", Decimal("1500.00")),
    ("1.234.567,89", "EUR", Decimal("1234567.89")),
    ("EUR 1 200,50", "EUR", Decimal("1200.50")),
    ("1475000", "GNF", Decimal(1475000)),       # valeur déjà normalisée (V23)
])
def test_amounts_read_deterministically(raw, currency, expected):
    got = parse_amount(raw, currency)
    assert not isinstance(got, Problem), got
    assert got.value == expected and isinstance(got.value, Decimal)


@pytest.mark.parametrize(("raw", "currency", "code"), [
    ("1,500", "EUR", "ambiguous_amount"),       # 1,5 ou 1 500 ?
    ("1.500", None, "ambiguous_amount"),
    ("1500,50", "GNF", "invalid_amount"),       # pas de centimes en GNF
    ("1.5000", "EUR", "invalid_amount"),
    ("15 00", "GNF", "invalid_amount"),          # groupement irrégulier
    ("1 2 3", None, "invalid_amount"),
    ("(1 500)", "GNF", "negative_amount"),       # avoir : non pris en charge
    ("-200 EUR", "EUR", "negative_amount"),
    ("1 500 EUR", "GNF", "conflicting_currency"),
    ("1 500 EUR GNF", None, "conflicting_currency"),
    ("100 EUR 50", "EUR", "invalid_amount"),
    ("douze mille", "GNF", "invalid_amount"),
    ("", "GNF", "missing_value"),
    ("9" * 80, "GNF", "invalid_amount"),
])
def test_amount_problems_are_named_never_guessed(raw, currency, code):
    got = parse_amount(raw, currency)
    assert isinstance(got, Problem) and got.code == code


@pytest.mark.parametrize(("raw", "expected"), [
    ("2026-03-01", date(2026, 3, 1)), ("01/03/2026", date(2026, 3, 1)), ("1.3.2026", date(2026, 3, 1)),
    ("1er mars 2026", date(2026, 3, 1)), ("15 févr. 2026", date(2026, 2, 15)), ("3 Août 2026", date(2026, 8, 3)),
])
def test_dates(raw, expected):
    assert parse_date(raw) == expected


@pytest.mark.parametrize(("raw", "code"), [
    ("01/03/26", "ambiguous_date"), ("31/02/2026", "invalid_date"), ("3 brumaire 2026", "invalid_date"),
    ("2026/03/01", "invalid_date"), ("", "missing_value"),
])
def test_date_problems(raw, code):
    got = parse_date(raw)
    assert isinstance(got, Problem) and got.code == code


# --- politiques ----------------------------------------------------------------------

def test_shipped_policies_load_and_are_coherent():
    policies = load_policies()
    assert {"kora-finance.invoice", "guinea-tender.dao", "generic.document"} <= set(policies)
    assert all(p.human_validation for p in policies.values())
    with pytest.raises(KeyError):
        get_policy("inconnue")


@pytest.mark.parametrize("bad", [
    {"fields": [{"name": "m", "kind": "amount"}]},                                    # montant sans devise
    {"fields": [{"name": "d", "kind": "date"}], "checks": [{"type": "sum", "total": "d", "parts": ["d"]}]},
    {"fields": [{"name": "d", "kind": "date"}, {"name": "d", "kind": "date"}]},
    {"fields": [{"name": "d", "kind": "date"}], "human_validation": False},          # non désactivable
    {"fields": [{"name": "d", "kind": "date"}], "allowed_currencies": ["BTC"]},
    {"fields": [{"name": "d", "kind": "date"}], "checks": [{"type": "exec", "code": "x"}]},
])
def test_incoherent_policies_are_refused(bad):
    with pytest.raises(ValidationError):
        QualityPolicy.model_validate({"id": "t.x", "app": "t", "description": "t", **bad})


def test_policy_file_is_plain_data():
    raw = json.loads(_POLICIES.read_text(encoding="utf-8"))
    assert raw["version"] == 1 and isinstance(raw["policies"], list)


# --- évaluation : facture Kora -------------------------------------------------------------

def test_clean_invoice_is_ready_but_still_needs_a_human():
    r = ev(KORA, invoice(), today=TODAY)
    assert r.decision == "ready" and r.issues == () and r.human_validation_required
    assert r.values["montant_ttc"] == "1475000" and r.values["date_document"] == "2026-12-02"
    assert "sum:montant_ttc/montant_ht/tva" in r.checks_passed
    assert "date_order:date_document/date_echeance" in r.checks_skipped   # échéance facultative absente


def test_eur_amounts_are_quantized_to_cents():
    r = ev(KORA, invoice(devise="EUR", montant_ht="100", tva="18,00", montant_ttc="118"), today=TODAY)
    assert r.decision == "ready", codes(r)
    assert (r.values["montant_ht"], r.values["tva"], r.values["montant_ttc"]) == ("100.00", "18.00", "118.00")


def test_sum_mismatch_blocks_with_explanation():
    r = ev(KORA, invoice(montant_ttc="1 475 001"), today=TODAY)
    assert r.decision == "blocked" and codes(r) == ["sum_mismatch"]
    assert "1475001" in r.issues[0].message and "1475000" in r.issues[0].message


def test_missing_required_field_blocks():
    r = ev(KORA, invoice(numero=None), today=TODAY)
    assert r.decision == "blocked" and codes(r) == ["missing_field"] and r.issues[0].field == "numero"


def test_two_different_totals_block_and_keep_both_sources():
    cands = invoice() + [c("montant_ttc", "1 745 000", page=2)]
    r = ev(KORA, cands, today=TODAY)
    issue = next(i for i in r.issues if i.code == "conflicting_values")
    assert issue.severity == "block" and {s.page for s in issue.sources} == {1, 2}
    assert "montant_ttc" not in r.values


def test_same_value_written_twice_is_not_a_conflict():
    r = ev(KORA, invoice() + [c("montant_ttc", "1.475.000", page=2)], today=TODAY)
    assert r.decision == "ready", codes(r)


def test_ambiguous_eur_amount_blocks_and_no_suggestion_value_is_kept():
    r = ev(KORA, invoice(devise="EUR", montant_ht="1,500", tva="0", montant_ttc="1,500"), today=TODAY)
    assert r.decision == "blocked" and "ambiguous_amount" in codes(r)
    assert "montant_ht" not in r.values and "montant_ttc" not in r.values


def test_credit_note_is_blocked_not_silently_accepted():
    r = ev(KORA, invoice(montant_ht="(1 250 000)"), today=TODAY)
    assert r.decision == "blocked" and "negative_amount" in codes(r)


def test_zero_net_amount_blocks():
    r = ev(KORA, invoice(montant_ht="0", tva="0", montant_ttc="0"), today=TODAY)
    assert codes(r) == ["nonpositive_amount"] and r.decision == "blocked"


def test_currency_unknown_blocks_amounts():
    r = ev(KORA, invoice(devise="BTC"), today=TODAY)
    assert r.decision == "blocked"
    assert {"unsupported_currency", "amount_without_currency"} <= set(codes(r))


def test_inline_currency_contradicting_document_blocks():
    r = ev(KORA, invoice(montant_ttc="1 475 000 EUR"), today=TODAY)
    assert "conflicting_currency" in codes(r) and r.decision == "blocked"


def test_due_date_before_issue_date_blocks():
    r = ev(KORA, invoice(date_echeance="01/12/2026"), today=TODAY)
    assert codes(r) == ["date_order"] and r.decision == "blocked"


def test_future_or_very_old_invoice_needs_review():
    assert codes(ev(KORA, invoice(date_document="10/12/2026"), today=TODAY)) == ["date_out_of_window"]
    old = ev(KORA, invoice(date_document="01/01/2020"), today=TODAY)
    assert old.decision == "review" and codes(old) == ["date_out_of_window"]


def test_ocr_date_conflict_retains_both_readings_and_requires_human_correction():
    page = OcrPage(
        number=1, method="tesseract", confidence=99, text="Facture N° FAC-42\nDate : 05/12/2028",
        line_checks=[OcrLineCheck(line=2, primary_confidence=96, text="Date : 05/12/2026", confidence=93)],
    )
    analysis = analyze(OcrResult(mime_type="image/png", pages=[page]))
    issued = next(field for field in analysis.fields if field.name == "date_document")
    assert (issued.value, issued.origin, issued.method, issued.ocr_confidence, issued.evidence) == (
        "2028-12-05", "ocr", "tesseract", 96, "Date : 05/12/2028",
    )
    alternate = issued.alternate_readings[0]
    assert (alternate.value, alternate.page, alternate.evidence, alternate.method, alternate.ocr_confidence) == (
        "2026-12-05", 1, "Date : 05/12/2026", "tesseract_line_autocontrast", 93,
    )
    assert "divergence_ocr" in issued.review_reasons
    cands, reasons = from_analysis(analysis)
    cands += [cand for cand in invoice() if cand.field not in {"numero", "date_document"}]
    report = ev(KORA, cands, today=TODAY, upstream_reasons=reasons)
    assert report.decision == "blocked" and "date_document" not in report.values
    assert "conflicting_values" in codes(report)
    revised = ev(KORA, cands + [c("date_document", "2026-12-05", origin="human")],
                 today=TODAY, upstream_reasons=reasons)
    assert revised.decision == "review" and revised.corrected_fields == ("date_document",)
    assert "human_correction:date_document" in {issue.id for issue in revised.to_review}


def test_matching_high_confidence_ocr_cannot_promote_critical_values_automatically():
    cands = [c(cand.field, cand.raw, conf=99, origin="ocr") for cand in invoice()]
    report = ev(KORA, cands, today=TODAY)
    critical = {"date_document", "montant_ht", "tva", "montant_ttc"}
    assert not critical.intersection(report.values)
    assert {issue.field for issue in report.to_review} == critical
    assert "sum:montant_ttc/montant_ht/tva" in report.checks_passed
    with pytest.raises(QualityRefused, match="points de relecture"):
        decide(report, submitted_by="operator", reviewer="reviewer", reviewer_roles=ROLES, approve=True)


def test_two_digit_year_blocks():
    assert "ambiguous_date" in codes(ev(KORA, invoice(date_document="02/12/26"), today=TODAY))


def test_low_confidence_needs_review_not_block():
    cands = [x if x.field != "montant_ht" else c("montant_ht", x.raw, conf=70) for x in invoice()]
    r = ev(KORA, cands, today=TODAY)
    assert r.decision == "review" and codes(r) == ["low_confidence"]


def test_llm_amount_is_never_a_certain_business_value():
    cands = [x if x.field != "tva" else c("tva", "225 000", conf=99, origin="llm") for x in invoice()]
    r = ev(KORA, cands, today=TODAY)
    assert r.decision == "blocked" and "llm_estimate" in codes(r) and "tva" not in r.values
    assert "sum:montant_ttc/montant_ht/tva" in r.checks_skipped


def test_llm_optional_text_only_needs_review():
    r = ev(KORA, invoice() + [c("nif", "123456789", origin="llm")], today=TODAY)
    assert r.decision == "review" and codes(r) == ["llm_estimate"]


def test_human_correction_supersedes_automatic_reads_but_must_be_reviewed():
    cands = invoice(montant_ttc="1 745 000") + [c("montant_ttc", "1 475 000", conf=100, origin="human")]
    r = ev(KORA, cands, today=TODAY)
    assert r.decision == "review" and codes(r) == ["human_correction"]
    assert r.values["montant_ttc"] == "1475000" and r.corrected_fields == ("montant_ttc",)
    assert {s.origin for s in r.issues[0].sources} == {"rule", "human"}  # lecture remplacée + correction


def test_human_value_cannot_launder_a_model_estimate():
    """Sonde de la relecture #64 : estimation du modèle + « human » de confiance 10."""
    cands = [x for x in invoice() if x.field != "montant_ttc"] + [
        c("montant_ttc", "1 475 000", conf=40, origin="llm"), c("montant_ttc", "1 475 000", conf=10, origin="human")]
    r = ev(KORA, cands, today=TODAY)
    assert r.decision == "review" and codes(r) == ["human_correction"]
    with pytest.raises(QualityRefused) as e:
        decide(r, submitted_by="agent", reviewer="chef", reviewer_roles=ROLES, approve=True)
    assert e.value.code == "unacknowledged" and "human_correction:montant_ttc" in str(e.value)
    d = decide(r, submitted_by="agent", reviewer="chef", reviewer_roles=ROLES, approve=True,
               acknowledged=("human_correction:montant_ttc",))
    assert d.corrected_fields == ("montant_ttc",) and d.detail()["corrected_fields"] == ["montant_ttc"]


def test_model_value_confirmed_by_a_rule_read_is_review_not_block():
    r = ev(KORA, invoice() + [c("tva", "225 000", conf=80, origin="llm")], today=TODAY)
    assert r.decision == "review" and codes(r) == ["llm_estimate"] and r.values["tva"] == "225000"
    assert "confirmé par une lecture déterministe" in r.issues[0].message


def test_acknowledged_keeps_only_codes_present_in_the_report():
    cands = [x if x.field != "montant_ht" else c("montant_ht", x.raw, conf=70) for x in invoice()]
    d = decide(ev(KORA, cands, today=TODAY), submitted_by="a", reviewer="b", reviewer_roles=ROLES,
               approve=True, acknowledged=("low_confidence:montant_ht", "texte libre <script>"))
    assert d.acknowledged == ("low_confidence:montant_ht",)


def test_identifier_pattern_and_unknown_fields():
    r = ev(KORA, invoice() + [c("nif", "??"), c("iban", "GN00")], today=TODAY)
    assert codes(r) == ["invalid_identifier"] and r.ignored_fields == ("iban",)


def test_upstream_reasons_are_kept_for_review():
    r = ev(KORA, invoice(), today=TODAY, upstream_reasons=["confiance OCR faible page 2"])
    assert r.decision == "review" and codes(r) == ["upstream_review"]


def test_report_is_replayable_and_digest_depends_on_inputs():
    a, b = ev(KORA, invoice(), today=TODAY), ev(KORA, list(reversed(invoice())), today=TODAY)
    assert a == b
    assert ev(KORA, invoice(tva="225 001"), today=TODAY).digest != a.digest
    assert ev(KORA, invoice(), today=date(2026, 12, 10)).digest != a.digest


def test_bounds():
    with pytest.raises(ValueError):
        Candidate("x", "1", 101)
    with pytest.raises(ValueError):
        ev(KORA, [c("numero", str(i)) for i in range(201)], today=TODAY)


# --- évaluation : DAO Guinea Tender ---------------------------------------------------

def test_dao_deadline_must_be_certain_and_in_the_future():
    ok = ev(DAO, [c("numero", "AO-2026-04"), c("date_limite_depot", "15 janvier 2027")], today=TODAY)
    assert ok.decision == "ready", codes(ok)
    passed = ev(DAO, [c("numero", "AO-2026-04"), c("date_limite_depot", "01/12/2026")], today=TODAY)
    assert codes(passed) == ["date_out_of_window"]
    missing = ev(DAO, [c("numero", "AO-2026-04")], today=TODAY)
    assert missing.decision == "blocked" and codes(missing) == ["missing_field"]
    weak = ev(DAO, [c("numero", "AO-2026-04"), c("date_limite_depot", "15/01/2027", conf=70)], today=TODAY)
    assert codes(weak) == ["low_confidence"]


# --- adaptateur V23 ----------------------------------------------------------------------

def test_from_document_analysis_end_to_end_with_v23():
    """Texte de facture synthétique → analyse V23 réelle → moteur V31."""
    page = ("FACTURE N° FAC-2026-118\nDate : 02/12/2026\nFournisseur : Société Exemple SARL\n"
            "Total HT : 1 250 000 GNF\nTVA 18 % : 225 000 GNF\nTotal TTC : 1 475 000 GNF\n")
    analysis = analyze(OcrResult(mime_type="application/pdf",
                                 pages=[OcrPage(number=1, text=page, method="text_layer")]))
    cands, reasons = from_analysis(analysis)
    assert {x.field for x in cands} >= {"numero", "montant_ttc", "devise"} and all(x.origin == "rule" for x in cands)
    r = ev(KORA, cands, today=TODAY, upstream_reasons=reasons)
    assert r.values.get("montant_ttc") == "1475000", (codes(r), [(x.field, x.raw) for x in cands])
    assert r.decision in ("ready", "review") and not r.blocking, codes(r)
    # Le même document, total falsifié : V31 bloque.
    bad = analyze(OcrResult(mime_type="application/pdf", pages=[OcrPage(
        number=1, text=page.replace("1 475 000", "1 745 000"), method="text_layer")]))
    cands, reasons = from_analysis(bad)
    assert ev(KORA, cands, today=TODAY, upstream_reasons=reasons).decision == "blocked"


# --- décision humaine --------------------------------------------------------------------

def test_blocked_report_cannot_be_approved_but_can_be_rejected():
    r = ev(KORA, invoice(montant_ttc="1"), today=TODAY)
    with pytest.raises(QualityRefused) as e:
        decide(r, submitted_by="agent", reviewer="chef", reviewer_roles=ROLES, approve=True)
    assert e.value.code == "blocked"
    d = decide(r, submitted_by="agent", reviewer="chef", reviewer_roles=ROLES, approve=False, reason="total faux")
    assert d.decision == "rejected" and d.issue_codes == ("sum_mismatch",)


def test_review_points_must_each_be_acknowledged():
    cands = [x if x.field != "montant_ht" else c("montant_ht", x.raw, conf=70) for x in invoice()]
    r = ev(KORA, cands, today=TODAY, upstream_reasons=["page 2 floue"])
    with pytest.raises(QualityRefused) as e:
        decide(r, submitted_by="agent", reviewer="chef", reviewer_roles=ROLES, approve=True,
               acknowledged=("low_confidence:montant_ht",))
    assert e.value.code == "unacknowledged" and "upstream_review:document" in str(e.value)
    d = decide(r, submitted_by="agent", reviewer="chef", reviewer_roles=ROLES, approve=True,
               acknowledged=("low_confidence:montant_ht", "upstream_review:document"))
    assert d.decision == "approved" and d.report_decision == "review"


@pytest.mark.parametrize(("kwargs", "code"), [
    ({"submitted_by": "chef", "reviewer": "chef"}, "self_validation"),
    ({"submitted_by": "agent", "reviewer": "chef", "reviewer_roles": frozenset({"viewer"})}, "missing_role"),
    ({"submitted_by": " ", "reviewer": "chef"}, "missing_actor"),
    ({"submitted_by": "agent", "reviewer": "chef", "approve": False}, "missing_reason"),
])
def test_decision_refusals(kwargs, code):
    r = ev(KORA, invoice(), today=TODAY)
    args = {"reviewer_roles": ROLES, "approve": True, **kwargs}
    with pytest.raises(QualityRefused) as e:
        decide(r, **args)
    assert e.value.code == code


def test_reason_is_cleaned_of_secrets():
    r = ev(KORA, invoice(), today=TODAY)
    d = decide(r, submitted_by="a", reviewer="b", reviewer_roles=ROLES, approve=False,
               reason="refus, token=abcd1234 voir Bearer xyz")
    assert "abcd1234" not in d.reason and "xyz" not in d.reason


def test_history_single_decision_idempotent_replay_and_conflict():
    h = MemoryQualityHistory()
    r = ev(KORA, invoice(), today=TODAY)
    ok = decide(r, submitted_by="a", reviewer="b", reviewer_roles=ROLES, approve=True)
    assert h.record("t1", ok)["decision"] == "approved"
    assert h.record("t1", ok)["decision"] == "approved" and len(h.history("t1", r.subject)) == 1
    no = decide(r, submitted_by="a", reviewer="b", reviewer_roles=ROLES, approve=False, reason="non")
    with pytest.raises(QualityConflict):
        h.record("t1", no)
    assert h.record("t2", no)["decision"] == "rejected"       # autre tenant : autre historique
    assert h.history("t1", r.subject)[0]["decision"] == "approved"


def test_concurrent_contrary_decisions_only_one_wins():
    h = MemoryQualityHistory()
    r = ev(KORA, invoice(), today=TODAY)
    ds = [decide(r, submitted_by="a", reviewer=f"r{i}", reviewer_roles=ROLES, approve=i % 2 == 0,
                 reason="motif") for i in range(8)]

    def attempt(d):
        try:
            return h.record("t", d)["reviewer"]
        except QualityConflict:
            return None

    with ThreadPoolExecutor(8) as pool:
        winners = {w for w in pool.map(attempt, ds) if w}
    assert len(winners) == 1 and len(h.history("t", r.subject)) == 1


def test_audit_failure_means_no_decision():
    h = MemoryQualityHistory()
    h.fail = True
    d = decide(ev(KORA, invoice(), today=TODAY), submitted_by="a", reviewer="b", reviewer_roles=ROLES,
               approve=True)
    with pytest.raises(AuditUnavailable):
        h.record("t", d)
    h.fail = False
    assert h.history("t", d.subject) == []


def test_history_detail_holds_no_document_values():
    h = MemoryQualityHistory()
    r = ev(KORA, invoice(), today=TODAY)
    h.record("t", decide(r, submitted_by="a", reviewer="b", reviewer_roles=ROLES, approve=True))
    blob = json.dumps(h.history("t", r.subject))
    assert "1475000" not in blob and "FAC-2026-118" not in blob


# --- relectures indépendantes de #64 (a9eaeb4) : un test par point ------------------------

def test_p1_each_review_point_is_acknowledged_individually_not_by_code():
    cands = [c(x.field, x.raw, conf=70) if x.field in ("montant_ht", "montant_ttc") else x for x in invoice()]
    r = ev(KORA, cands, today=TODAY)
    assert sorted(i.id for i in r.to_review) == ["low_confidence:montant_ht", "low_confidence:montant_ttc"]
    with pytest.raises(QualityRefused) as e:
        decide(r, submitted_by="a", reviewer="b", reviewer_roles=ROLES, approve=True,
               acknowledged=("low_confidence:montant_ht",))
    assert "low_confidence:montant_ttc" in str(e.value)
    with pytest.raises(QualityRefused):   # l'ancien acquittement par code ne suffit plus
        decide(r, submitted_by="a", reviewer="b", reviewer_roles=ROLES, approve=True,
               acknowledged=("low_confidence",))


def test_p1_repeated_issue_ids_are_distinct():
    r = ev(KORA, invoice(), today=TODAY, upstream_reasons=["page 2 floue", "page 3 floue"])
    assert [i.id for i in r.to_review] == ["upstream_review:document", "upstream_review:document#2"]


def test_p1_a_rejection_cannot_be_bypassed_by_reevaluating_another_day():
    h = MemoryQualityHistory()
    day1 = ev(KORA, invoice(), subject="facture-118", today=TODAY)
    h.record("t", decide(day1, submitted_by="a", reviewer="b", reviewer_roles=ROLES, approve=False,
                         reason="fournisseur inconnu"))
    day2 = ev(KORA, invoice(), subject="facture-118", today=date(2026, 12, 10))
    assert day2.digest != day1.digest and day2.subject == day1.subject
    with pytest.raises(QualityConflict):
        h.record("t", decide(day2, submitted_by="a", reviewer="c", reviewer_roles=ROLES, approve=True))
    assert [d["decision"] for d in h.history("t", "facture-118")] == ["rejected"]


def test_p1_digest_covers_subject_policy_content_and_upstream_reasons():
    base = ev(KORA, invoice(), today=TODAY)
    assert ev(KORA, invoice(), today=TODAY, upstream_reasons=["page 2 illisible"]).digest != base.digest
    assert ev(KORA, invoice(), subject="doc-2", today=TODAY).digest != base.digest
    tweaked = QualityPolicy.model_validate({**KORA.model_dump(), "fields": [
        {**f.model_dump(), "min_confidence": 95} if f.name == "numero" else f.model_dump() for f in KORA.fields]})
    assert tweaked.id == KORA.id and ev(tweaked, invoice(), today=TODAY).digest != base.digest
    with pytest.raises(ValueError):
        ev(KORA, invoice(), subject="", today=TODAY)
    with pytest.raises(ValueError):
        ev(KORA, invoice(), subject="a b", today=TODAY)


def test_p2_very_low_confidence_on_amount_blocks():
    r = ev(KORA, [x if x.field != "montant_ttc" else c("montant_ttc", x.raw, conf=5) for x in invoice()],
           today=TODAY)
    assert r.decision == "blocked" and "very_low_confidence" in codes(r) and "montant_ttc" not in r.values


def test_p2_self_validation_is_case_insensitive():
    with pytest.raises(QualityRefused) as e:
        decide(ev(KORA, invoice(), today=TODAY), submitted_by="Alice", reviewer="alice ", reviewer_roles=ROLES,
               approve=True)
    assert e.value.code == "self_validation"


def test_p2_passed_dao_deadline_blocks():
    r = ev(DAO, [c("numero", "AO-2026-04"), c("date_limite_depot", "01/12/2026")], today=TODAY)
    assert r.decision == "blocked" and codes(r) == ["date_out_of_window"]


def test_p2_numbers_are_masked_in_free_text_reason():
    d = decide(ev(KORA, invoice(), today=TODAY), submitted_by="a", reviewer="b", reviewer_roles=ROLES,
               approve=False, reason="TTC 1 475 000 GNF, NIF 123456789, tél. 622.00.00.00")
    assert not any(ch.isdigit() for ch in d.reason) and "[nombre]" in d.reason


@pytest.mark.parametrize(("devise", "raw", "ok"), [
    ("USD", "03/04/2026", False),   # 3 avril ou 4 mars ?
    ("USD", "13/04/2026", True),    # 13 ne peut être un mois
    ("USD", "04/04/2026", True),    # identique dans les deux conventions
    ("USD", "2026-04-03", True),    # ISO
    ("GNF", "03/04/2026", True),    # convention guinéenne JJ/MM
])
def test_p2_day_month_ambiguity_for_month_first_currencies(devise, raw, ok):
    amounts = {"montant_ht": "100.00", "tva": "18.00", "montant_ttc": "118.00"} if devise == "USD" else {}
    r = ev(KORA, invoice(devise=devise, date_document=raw, **amounts), today=date(2026, 4, 20))
    assert ("ambiguous_date" not in codes(r)) is ok, codes(r)


def test_p3_empty_report_is_blocked():
    r = ev(get_policy("generic.document"), [], today=TODAY)
    assert r.decision == "blocked" and codes(r) == ["no_values"]


def test_p3_text_values_are_bounded():
    r = ev(KORA, invoice(numero="X" * 201), today=TODAY)
    assert "invalid_value" in codes(r) and r.decision == "blocked"


def test_same_subject_other_report_is_never_covered_by_the_stored_decision():
    """Relecture Q01-Q08 de 0566926 : même sujet, autres montants, même validateur."""
    h = MemoryQualityHistory()
    first = ev(KORA, invoice(), subject="facture-7", today=TODAY)
    h.record("t", decide(first, submitted_by="a", reviewer="b", reviewer_roles=ROLES, approve=True))
    other = ev(KORA, invoice(montant_ht="1 000 000", tva="180 000", montant_ttc="1 180 000"),
               subject="facture-7", today=TODAY)
    assert other.digest != first.digest
    with pytest.raises(QualityConflict):
        h.record("t", decide(other, submitted_by="a", reviewer="b", reviewer_roles=ROLES, approve=True))


def test_policy_fingerprint_and_digest_are_stable_across_processes():
    """Relecture V11-V20 de 136be52 : frozenset sérialisé selon PYTHONHASHSEED."""
    import os
    import subprocess
    import sys

    code = ("from datetime import date;from gateway.quality import Candidate, evaluate, get_policy;"
            "from gateway.quality.engine import policy_fingerprint;p=get_policy('kora-finance.invoice');"
            "r=evaluate(p,[Candidate('numero','F-1',90)],subject='s',today=date(2026,12,9));"
            "print(policy_fingerprint(p), r.digest)")
    app_dir = str(Path(__file__).resolve().parents[2] / "app")
    outs = {subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,  # noqa: S603
                           env={**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": app_dir}).stdout
            for seed in ("1", "2", "3", "4")}
    assert len(outs) == 1, outs


def test_digest_accepts_same_candidate_with_and_without_page():
    """Relecture V11-V20 de 7c5c640 : tri de listes mêlant page None et page entière."""
    cands = invoice() + [Candidate("numero", "FAC-2026-118", 90, "rule", None, ""),
                         Candidate("numero", "FAC-2026-118", 90, "rule", 2, "")]
    a = ev(KORA, cands, today=TODAY)
    assert a.digest == ev(KORA, list(reversed(cands)), today=TODAY).digest and "numero" in a.values


def test_digest_binds_the_visible_evidence_checked_by_the_reviewer():
    base = invoice(montant_ttc=None)
    first = Candidate("montant_ttc", "1 475 000 GNF", 70, "ocr", 2, "Total de la facture")
    second = Candidate("montant_ttc", "1 475 000 GNF", 70, "ocr", 2, "Sous-total du devis")
    assessed = ev(KORA, [*base, first], today=TODAY)
    changed = ev(KORA, [*base, second], today=TODAY)
    assert assessed.decision == changed.decision == "review"
    assert assessed.issues != changed.issues
    assert assessed.digest != changed.digest


def test_same_candidate_multiset_produces_the_same_review_report():
    extra = [
        Candidate("montant_ttc", "1 500 000 GNF", 95, "ocr", 2, "Total de la facture"),
        Candidate("montant_ttc", "1 475 000 GNF", 70, "ocr", 1, "Total du tableau"),
    ]
    candidates = [*invoice(), *extra]
    original = ev(KORA, candidates, today=TODAY)
    reordered = ev(KORA, list(reversed(candidates)), today=TODAY)
    assert original.digest == reordered.digest
    assert original == reordered
