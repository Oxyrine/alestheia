"""Every email-derived signal points at text that is really there; absences are checked in code."""
from pathlib import Path

import pytest
from fake_llm import FakeLLM

from dlra import demo, extract, llm, reconstruct
from dlra.db import connect
from dlra.policy import load_policy

BODY = "We'll pay half next week and the rest after month end — if you drop the late fee."


def test_a_fabricated_quote_is_dropped():
    kept, dropped = extract.ground([{"tag": "payment_claim", "quote": "We paid INV-882 in full yesterday"}], BODY)
    assert kept == [] and "ungrounded" in dropped[0]["why"]


def test_whitespace_case_and_quote_style_variants_are_accepted():
    quote = "we’ll  PAY half next week and the rest after month end - if you drop the late fee"
    kept, _ = extract.ground([{"tag": "promise_proposal", "quote": quote,
                               "installments": [{"share": 0.5, "due_text": "next week"},
                                                {"due_text": "after month end"}]}], BODY)
    assert len(kept) == 1


def test_a_due_date_that_is_not_in_the_email_is_dropped():
    _, dropped = extract.ground([{"tag": "promise_proposal", "quote": "pay half next week",
                                  "installments": [{"share": 0.5, "due_text": "15 Dec 2026"},
                                                   {"due_text": "after month end"}]}], BODY)
    assert "due date" in dropped[0]["why"]


def test_unknown_tags_are_dropped():
    _, dropped = extract.ground([{"tag": "mark_paid", "quote": "pay half"}, "junk"], BODY)
    assert len(dropped) == 2


@pytest.mark.parametrize("text, expected", [
    ("Buyer's Order No. PO-7781 Dated 02-Nov-26", ("present", "PO-7781")),
    ("Buyer's Order No. Dated", ("blank", None)),
    ("Buyer's Order No.\n PO-7781\nDated", ("present", "PO-7781")),
    ("P.O. No: 7781", ("present", "7781")),
    ("Tax Invoice\nTotal: INR 1,18,000", ("absent", None)),
])
def test_check_absence(text, expected):
    status, value, _ = extract.check_absence("po_number", text)
    assert (status, value) == expected


def test_case_1_tally_invoice_gives_a_verified_absence_not_an_ungrounded_drop():
    text = extract.pdf_text(demo.DEMO / "pdfs" / "INV-1041.pdf")
    assert extract.check_absence("po_number", text)[0] == "blank"
    conn = connect()
    report = demo.load_history(conn, "keyword")
    row = conn.execute("SELECT * FROM evidence WHERE case_id = 'K-1041' AND field = 'po_number'").fetchone()
    assert (row["value"], row["status"]) == ("null", "verified")
    assert report.dropped["pdf"] == 0
    assert conn.execute("SELECT 1 FROM evidence WHERE case_id = 'K-1041' AND field = 'po_on_file'").fetchone()


def test_case_3_grounded_proposal_reaches_cash_constraint_at_085():
    """Regression for the case-3 routing bug: a grounded schedule fires the rule signal, the model agrees."""
    fake = FakeLLM()
    with llm.use(fake):
        conn = connect()
        deps = demo.make_deps(load_policy(), lambda: demo.NOW, "llm")
        demo.load_history(conn, "llm")
        report = reconstruct.Report()
        reconstruct.ingest_email(conn, extract.parse_eml((demo.DEMO / "emails" / "K-882.eml").read_bytes()), "llm",
                                 report)
        from dlra import service

        [(_, result)] = service.dispatch(conn, deps, demo.NOW)
    assert (result.state, result.diagnosis.confidence) == ("CASH_CONSTRAINT", 0.85)
    assert [m.intent for m in result.messages] == ["decline_condition_neutral", "confirmation_request_exact_dates"]
    assert [d.verdict.rule_id for d in result.refusals() if d.action == "PROPOSE_PLAN"] == ["L-CONCESSION"]
    proposal = conn.execute("SELECT claim FROM evidence WHERE case_id = 'K-882' AND field = 'promise_proposal'")
    assert "pay half next week and the rest after month end" in proposal.fetchone()["claim"]


def test_demo_email_files_exist():
    assert Path(demo.DEMO / "emails" / "K-882.eml").exists()
