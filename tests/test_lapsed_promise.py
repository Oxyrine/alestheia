"""A buyer's own exact-date promise that passes with no money is a broken promise, not a plan to confirm (blind-11)."""
import copy
from datetime import date

from fake_llm import FakeLLM

from dlra import extract, llm
from dlra.models import State as S
from dlra.promises import exact_date, lapsed, parse_due
from dlra.rules import check_transition
from eval import world
from eval.run import _deps

QUOTE = "Payment of Rs 1,94,700 against NE/2611/076 will be done on Monday, 07-12-2026 positively."


def _tags(body):
    tags = extract.keyword_tags(body)
    if QUOTE in body:
        tags.append({"tag": "promise_proposal", "quote": QUOTE, "conditions": [],
                     "installments": [{"amount_rupees": 194700, "share": None, "due_text": "Monday, 07-12-2026"}]})
    return tags


def _run(case, snapshot=True):
    # the model reads it as a cash plan, as the real one did: the code's lapsed-promise signal must still win
    with llm.use(FakeLLM(states={"NE/2611/076": "CASH_CONSTRAINT"}, email_tags=_tags)):
        built, _ = world.build(case, _deps("llm"), "llm")
        return world.snapshot(built) if snapshot else built


def _blind11():
    return next(c for c in world.load_cases("blind") if c["id"] == "blind-11")


def test_a_weekday_before_the_date_still_parses_and_a_past_date_never_activates():
    today = date(2026, 12, 14)
    assert exact_date("Monday, 07-12-2026", today) == date(2026, 12, 7)
    assert exact_date("on Mon 07/12/2026", today) == date(2026, 12, 7)
    assert parse_due("Monday, 07-12-2026", today) is None
    assert parse_due("Friday, 18-12-2026", today) == date(2026, 12, 18)


def test_only_an_unconditional_promise_with_every_date_exact_and_past_grace_has_lapsed():
    today = date(2026, 12, 14)
    assert lapsed(["Monday, 07-12-2026"], [], today, 2)
    assert not lapsed(["13-12-2026"], [], today, 2)            # inside the grace days
    assert not lapsed(["next week"], [], today, 2)             # not an exact date
    assert not lapsed(["07-12-2026"], ["waive the fee"], today, 2)
    assert not lapsed(["07-12-2026", "next month"], [], today, 2)
    assert not lapsed([], [], today, 2)


def test_a_cash_plan_can_break_only_on_a_missed_deadline():
    assert check_transition(S.CASH_CONSTRAINT, S.PROMISE_BROKEN, deadline_missed=True)[0]
    assert not check_transition(S.CASH_CONSTRAINT, S.PROMISE_BROKEN)[0]
    assert not check_transition(S.SILENT_UNKNOWN, S.PROMISE_BROKEN, deadline_missed=True)[0]


def test_blind_11_a_lapsed_promise_gets_a_card_and_no_message():
    pred = _run(_blind11())
    assert pred["state"] == "PROMISE_BROKEN"
    assert "promise_broken" in {c["kind"] for c in pred["cards"]}
    assert not [m for m in pred["messages"] if m["status"] in ("queued", "sent")]
    assert pred["promise"]["status"] == "broken"
    assert pred["promise"]["date_status"] == ["resolved"]


def test_a_promise_read_on_time_then_missed_moves_from_cash_constraint_to_broken():
    case = copy.deepcopy(_blind11())
    email = case["history"].pop()
    case["start"] = email["at"] = email["date"]  # read on 2 December, when 7 December was still ahead
    case["inputs"] = [email, *case["inputs"]]
    built = _run(case, snapshot=False)
    states = [r["state"] for r in built.conn.execute("SELECT state FROM decisions ORDER BY rowid")]
    assert states[0] == "CASH_CONSTRAINT" and states[-1] == "PROMISE_BROKEN"
    assert built.conn.execute("SELECT state FROM cases").fetchone()[0] == "PROMISE_BROKEN"
    assert built.conn.execute("SELECT 1 FROM cards WHERE kind = 'promise_broken'").fetchone()
