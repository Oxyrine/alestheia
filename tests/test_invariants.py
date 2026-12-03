"""Facts that fix the state are enforced in code: a model that contradicts one is overridden and a person is asked."""
from datetime import date

import pytest
from conftest import NOW
from test_diagnose_confidence import _bundle, _ev

from dlra import diagnose, llm, promises
from dlra.models import Installment, Payment, Promise, PromiseStatus, State

S = State


def _model(state, conf=0.95, cited=("E1",)):
    return lambda *_: {"state": state, "confidence": conf, "cited_evidence_ids": list(cited), "rationale": "x"}


def _receipt():
    return Payment(id="PAY-1", amount_paise=118, value_date=date(2026, 11, 20), narration="NEFT")


def _promise(status):
    return Promise(id="P", invoice_ids=["INV-1"], status=status, buyer_confirmed=True, policy_ok=True,
                   installments=[Installment(amount_paise=118, due_text="2026-12-03", due_date=date(2026, 12, 3))])


def _contradicted(d, state):
    assert d.state == state and d.confidence == 0.5
    assert any(s.startswith("INVARIANT") for s in d.signals)


# the "statement received and tallied" email: routine contact, not a plan or a cash problem
ROUTINE = _ev("E1", "debt_ack")


def test_an_unallocated_receipt_beats_a_model_that_says_cash_constraint(policy):
    bundle = _bundle([ROUTINE]).model_copy(update={"payments": [_receipt()]})
    with llm.use(_model("CASH_CONSTRAINT")):
        _contradicted(diagnose.propose(bundle, policy, NOW), S.PAID_UNMATCHED)


def test_an_active_promise_beats_a_model_that_says_cash_constraint(policy):
    bundle = _bundle([ROUTINE]).model_copy(update={"promise": _promise(PromiseStatus.ACTIVE)})
    with llm.use(_model("CASH_CONSTRAINT")):
        _contradicted(diagnose.propose(bundle, policy, NOW), S.PROMISE_ACTIVE)


def test_a_reported_payment_beats_a_model_that_says_silent(policy):
    bundle = _bundle([ROUTINE], payment_reported=True)
    with llm.use(_model("SILENT_UNKNOWN")):
        _contradicted(diagnose.propose(bundle, policy, NOW), S.PAID_UNMATCHED)


def test_an_open_dispute_beats_a_model_that_says_paperwork(policy):
    bundle = _bundle([_ev("E1", "dispute")], dispute_open=True)
    with llm.use(_model("PAPERWORK")):
        _contradicted(diagnose.propose(bundle, policy, NOW), S.DISPUTE)


def test_when_two_facts_clash_the_model_does_not_get_to_pick(policy):
    """A dispute and an unallocated receipt: the rules call it ambiguous, and the model may not break the tie."""
    bundle = _bundle([_ev("E1", "dispute")], dispute_open=True).model_copy(update={"payments": [_receipt()]})
    with llm.use(_model("CASH_CONSTRAINT")):
        d = diagnose.propose(bundle, policy, NOW)
    assert d.state in (S.PAID_UNMATCHED, S.DISPUTE) and d.confidence <= 0.5


@pytest.mark.parametrize("state", [S.PAID_UNMATCHED, S.DISPUTE])
def test_a_model_that_agrees_is_not_flagged(policy, state):
    bundle = (_bundle([_ev("E1", "dispute")], dispute_open=True) if state == S.DISPUTE
              else _bundle([ROUTINE]).model_copy(update={"payments": [_receipt()]}))
    with llm.use(_model(str(state))):
        d = diagnose.propose(bundle, policy, NOW)
    assert d.state == state and d.confidence == 0.85
    assert not any(s.startswith("INVARIANT") for s in d.signals)


def test_the_model_is_not_overridden_when_no_fact_binds(policy):
    with llm.use(_model("SILENT_UNKNOWN")):
        d = diagnose.propose(_bundle([ROUTINE]), policy, NOW)
    assert not any(s.startswith("INVARIANT") for s in d.signals)


# --- an incomplete plan is kept, not dropped -------------------------------------------------------------

TWO_PARTS = {"invoice_ids": ["INV-1"], "installments": [{"due_text": "next week"}, {"due_text": "after month end"}]}


def test_in_two_parts_with_no_split_is_kept_as_an_equal_split_marked_inferred():
    p = promises.build_promise(TWO_PARTS, 100_000_00, date(2026, 12, 2), "P", infer_equal=True)
    assert [i.amount_paise for i in p.installments] == [50_000_00, 50_000_00]
    assert p.inferred == ["amounts"] and p.status == PromiseStatus.PROPOSED and not p.buyer_confirmed


def test_without_the_flag_an_unstated_split_is_still_refused():
    with pytest.raises(ValueError):
        promises.build_promise(TWO_PARTS, 100_000_00, date(2026, 12, 2), "P")


def test_a_stated_split_is_never_overwritten_by_an_inference():
    stated = {"invoice_ids": ["INV-1"], "installments": [{"amount_paise": 30_000_00, "due_text": "next week"},
                                                         {"due_text": "after month end"}]}
    p = promises.build_promise(stated, 100_000_00, date(2026, 12, 2), "P", infer_equal=True)
    assert [i.amount_paise for i in p.installments] == [30_000_00, 70_000_00] and p.inferred == []


def test_an_inferred_split_is_put_to_the_buyer_to_confirm(policy):
    from test_draft import BUNDLE

    from dlra import draft
    extra = {"installments_paise": [5, 5], "amounts_inferred": True}
    _, body, _ = draft.draft("confirmation_request_exact_dates", BUNDLE, extra, policy, use_llm=False)
    assert "confirm the amount of each part" in body
    _, plain, _ = draft.draft("confirmation_request_exact_dates", BUNDLE, {"installments_paise": [5, 5]}, policy,
                              use_llm=False)
    assert "assumed" not in plain


# --- regression: blind-07, a contact-change email whose "release payment this week" was read as a plan -------

PLAN = {"invoice_ids": ["INV-1"], "installments": [{"due_text": "this week"}]}


def _redirect_bundle(extra=()):
    from dlra.models import Contact
    unverified = [Contact(id="c1", customer_id="C1", email="accounts@harbourlite.example", status="conflicting"),
                  Contact(id="c2", customer_id="C1", email="accounts@harbourlite-finance.example",
                          status="conflicting")]
    return _bundle([_ev("E1", "contact_change"), _ev("E2", "promise_proposal"), *extra], promise_extract=PLAN
                   ).model_copy(update={"contacts": unverified})


def test_a_plan_that_comes_with_an_unverified_contact_change_is_silent_unknown(policy):
    bundle = _redirect_bundle()
    assert diagnose.rule_state(diagnose.rule_signals(bundle, policy, NOW)).state == S.SILENT_UNKNOWN
    with llm.use(_model("CASH_CONSTRAINT", 0.9)):
        d = diagnose.propose(bundle, policy, NOW)
    assert d.state == S.SILENT_UNKNOWN


def test_a_plan_from_a_verified_contact_is_still_a_plan(policy):
    bundle = _bundle([_ev("E1", "promise_proposal")], promise_extract=PLAN)
    assert diagnose.rule_state(diagnose.rule_signals(bundle, policy, NOW)).state == S.CASH_CONSTRAINT


def test_a_payment_date_in_any_common_form_is_read_and_a_bad_one_never_crashes():
    from dlra import loader, reconstruct
    for text in ("02-Dec-2026", "2 Dec 2026", "02/12/2026", "2026-12-02", "02 December 2026"):
        assert reconstruct.iso_date(text) == "2026-12-02"
    assert reconstruct.iso_date("last Tuesday") is None and reconstruct.iso_date(None) is None
    assert loader.payment_matches_report({"paid_on": "02-Dec-2026", "amount_paise": 100}, []) is False



def test_a_plan_email_dated_before_the_invoice_is_not_a_plan_for_it(policy):
    """Demo case K-1089: a September 'payment is scheduled as usual' reply was read as a plan for an October invoice."""
    from fake_llm import FakeLLM

    from dlra import demo, extract
    from dlra.db import connect
    from dlra.policy import load_policy

    def tags(body):  # a model that over-reads the routine reply as a payment schedule
        plan = [{"tag": "promise_proposal", "quote": "Payment for the open bill is scheduled as usual.",
                 "installments": [{"share": None, "amount_rupees": None, "due_text": "as usual"}], "conditions": []}]
        return extract.keyword_tags(body) + (plan if "scheduled as usual" in body else [])

    conn = connect()
    with llm.use(FakeLLM(email_tags=tags)):
        demo.run(conn, demo.make_deps(load_policy(), lambda: demo.NOW, "llm"), "llm", say=lambda *_: None)
    state = conn.execute("SELECT state FROM cases WHERE id = 'K-1089'").fetchone()[0]
    assert state == "SILENT_UNKNOWN"
