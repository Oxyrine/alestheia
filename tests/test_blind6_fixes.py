"""Fixes found by the third blind set (now seen_blind/blind6-*) and the observed holdout. Keyword mode: no model."""
from dlra import draft, extract
from dlra.policy import load_policy
from eval import world
from eval.run import _deps


def _run(set_name: str, case_id: str):
    case = next(c for c in world.load_cases(set_name) if c["id"] == case_id)
    built, _ = world.build(case, _deps("keyword"), "keyword")
    return world.snapshot(built)


def test_invoice_numbers_in_any_ledger_format_are_found():
    known = ["DE/2026/2207", "DE/2026/22", "SB/26-27/0188"]
    text = "Payment for invoice DE/2026/2207 has been made, and INV-12 too."
    assert extract.invoice_numbers(text, known) == ["DE/2026/2207", "INV-12"]


def test_mail_citing_a_non_inv_number_from_a_lookalike_domain_is_filed_and_held():
    pred = _run("seen_blind", "blind6-04")
    assert pred["state"] is not None
    assert "low_conf_contact" in {c["kind"] for c in pred["cards"]}
    assert not [m for m in pred["messages"] if m["status"] == "sent"]


def test_a_buyer_link_utr_that_the_bank_shows_settles_the_invoice():
    pred = _run("seen_blind", "blind6-05")
    assert pred["final_state"] == "RESOLVED"
    assert not any("thank" in m["text"].lower() and "for the payment" in m["text"].lower() for m in pred["messages"])


def test_a_payment_claim_with_a_utr_is_never_thanked_for_and_its_expiry_is_asked_about():
    pred = _run("holdout", "holdout-02")
    sent = [m for m in pred["messages"] if m["status"] == "sent"]
    assert "ask_bank_reference_after_expiry" in [m["intent"] for m in sent]
    assert not any(draft._ASSERTS_PAYMENT.search(m["text"]) for m in sent)
    assert "reported_payment_not_found" in {c["kind"] for c in pred["cards"]}


def test_a_dateless_two_part_plan_is_kept_with_unresolved_dates():
    body = "We can pay this in two parts, but only if you waive the interest on the delayed payment."
    tag = {"tag": "promise_proposal", "quote": body, "installments": [{"due_text": None}, {"due_text": None}],
           "conditions": [{"text": "waive the interest on the delayed payment", "code": "interest_waiver"}]}
    kept, dropped = extract.ground([tag], body)
    assert kept and not dropped
    invented = {**tag, "installments": [{"due_text": "15 December"}, {"due_text": None}]}
    assert extract.ground([invented], body)[1]  # a date that is not in the email is still dropped


def test_a_draft_that_says_an_unconfirmed_payment_was_received_fails():
    facts = {"invoice": "INV-1", "buyer": "B", "supplier": "S"}
    bad = draft.problems("Payment received for INV-1", "We thank you for the payment against INV-1.", facts,
                         load_policy())
    assert any("payment was received" in p for p in bad)
    good = draft.problems("INV-1", "Thank you for letting us know about the payment for INV-1.", facts, load_policy())
    assert not good
