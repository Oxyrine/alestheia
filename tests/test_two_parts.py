"""'In two parts' with no split: equal instalments, dates unresolved, nothing active until exact dates are confirmed."""
from datetime import date

from dlra import promises
from dlra.models import PromiseStatus
from dlra.policy import load_policy
from eval import run as eval_run
from eval import world


def _built():
    case = next(c for c in world.load_cases("main") if c["id"] == "cash-plan-relative-dates-02")
    built, _ = world.build(case, eval_run._deps("keyword"), "keyword")
    return case, built, world.snapshot(built)


def test_in_two_parts_becomes_two_equal_unresolved_instalments_and_is_not_active():
    case, _, snap = _built()
    assert "in two parts" in " ".join(i.get("body", "") for i in case["inputs"] + case["history"])
    p = snap["promise"]
    gross = next(i["gross_paise"] for i in case["invoices"] if i["number"] == case["case_invoice"])
    assert len(p["amounts"]) == 2 and abs(p["amounts"][0] - p["amounts"][1]) <= 100 and sum(p["amounts"]) == gross
    assert p["date_status"] == ["unresolved"] and p["inferred"] == ["amounts"]
    assert p["status"] == str(PromiseStatus.AWAITING_CONFIRMATION) and p["buyer_confirmed"] is False
    asks = [m for m in snap["messages"] if m["intent"] == "confirmation_request_exact_dates"]
    assert asks and "confirm the amount of each part" in asks[0]["text"]


def test_exact_dates_from_the_buyer_are_what_activates_it():
    _, built, _ = _built()
    from dlra import loader
    promise = loader.load_bundle(built.conn, built.case_id, built.clock.now).promise
    assert promise.status == PromiseStatus.AWAITING_CONFIRMATION
    today = built.clock.now.date()
    policy = load_policy()
    vague, _ = promises.confirm(promise, ["next week", "after month end"], policy.limits, today)
    assert vague.status != PromiseStatus.ACTIVE
    exact = [date(2026, 12, 10).isoformat(), date(2026, 12, 31).isoformat()]
    done, violations = promises.confirm(promise, exact, policy.limits, today)
    assert not violations and done.status == PromiseStatus.ACTIVE and done.buyer_confirmed
    assert [i.amount_paise for i in done.installments] == [i.amount_paise for i in promise.installments]
