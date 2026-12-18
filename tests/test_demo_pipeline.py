"""The six demo outcomes, built from the files in data/demo/ by the real pipeline (ingestion, extraction,
diagnosis, engine, outbox). With a stand-in model that agrees, and with no model at all."""
import pytest
from fake_llm import FakeLLM

from dlra import demo, llm
from dlra.db import connect
from dlra.policy import load_policy


def replay(mode: str):
    conn = connect()
    deps = demo.make_deps(load_policy(), lambda: demo.NOW, mode)
    sent = demo.run(conn, deps, mode, say=lambda *_: None)
    return conn, sent


def cards(conn, case_id):
    return {r["kind"] for r in conn.execute("SELECT kind FROM cards WHERE case_id = ?", (case_id,))}


def refused(conn, case_id):
    return {(r["action"], r["rule_id"]) for r in conn.execute(
        "SELECT action, rule_id FROM decisions WHERE case_id = ? AND allowed = 0", (case_id,))}


def state(conn, case_id):
    row = conn.execute("SELECT state, diagnosis_confidence, under_review FROM cases WHERE id = ?", (case_id,)).fetchone()
    return row["state"], row["diagnosis_confidence"], bool(row["under_review"])


@pytest.fixture(scope="module")
def agent():
    with llm.use(FakeLLM()):
        yield replay("llm")


def test_every_demo_contact_is_verified_except_case_5(agent):
    from dlra import loader

    conn, _ = agent
    for case_id in ("K-1041", "K-1052", "K-882", "K-1060", "K-1089"):
        ledger = [c for c in loader.load_bundle(conn, case_id, demo.NOW).contacts if c.source == "ledger"]
        assert [c.status for c in ledger] == ["verified"], case_id
    assert {c.status for c in loader.load_bundle(conn, "K-1077", demo.NOW).contacts} == {"conflicting"}


def test_case_1_missing_po(agent):
    conn, _ = agent
    assert state(conn, "K-1041") == ("PAPERWORK", 0.85, False)
    assert cards(conn, "K-1041") == {"material_correction"}
    assert ("ESCALATION", "S-PAPERWORK-F1") in refused(conn, "K-1041")


def test_case_2_dispute_blocks_the_queued_reminder(agent):
    conn, _ = agent
    assert state(conn, "K-1052")[0] == "DISPUTE"
    assert "dispute_dossier" in cards(conn, "K-1052")
    blocked = conn.execute("SELECT rule_id FROM messages WHERE case_id = 'K-1052' AND intent = 'payment_reminder'")
    assert blocked.fetchone()["rule_id"] == "H-04"
    sent = {r["intent"] for r in conn.execute("SELECT intent FROM messages WHERE case_id = 'K-1052' AND status = 'sent'")}
    assert sent == {"dispute_ack_request_evidence"}


def test_case_3_promise_refusal_without_leak(agent):
    conn, sent = agent
    assert state(conn, "K-882") == ("CASH_CONSTRAINT", 0.85, False)
    assert ("PROPOSE_PLAN", "L-CONCESSION") in refused(conn, "K-882")
    assert "out_of_policy_request" in cards(conn, "K-882")
    bodies = [body for to, _, body, *_ in sent if to.startswith("finance@nilvarsha")]
    assert len(bodies) == 2 and not any("60 days" in b or "25%" in b for b in bodies)


def test_case_4_two_candidates_nothing_posted(agent):
    conn, _ = agent
    assert state(conn, "K-1060")[0] == "PAID_UNMATCHED"
    card = conn.execute("SELECT reason FROM cards WHERE case_id = 'K-1060' AND kind = 'ambiguous_allocation'").fetchone()
    assert card["reason"] == "Likely, but not proven: no invoice reference (G-PAY) and TDS not evidenced (H-03)."
    assert not conn.execute("SELECT 1 FROM allocations WHERE status = 'confirmed'").fetchone()
    candidates = conn.execute("SELECT candidate, invoice_id FROM allocations WHERE status = 'proposed' "
                              "ORDER BY candidate, invoice_id").fetchall()
    sets = {}
    for row in candidates:
        sets.setdefault(row["candidate"], set()).add(row["invoice_id"])
    assert sets == {0: {"INV-1060", "INV-1061", "INV-1062"}, 1: {"INV-1060", "INV-1063"}}


def test_case_5_refuses_to_send_and_names_the_fraud_pattern(agent):
    conn, sent = agent
    assert not any("godhuli" in to for to, *_ in sent)
    assert ("NEUTRAL_QUESTION_ONCE", "H-02") in refused(conn, "K-1077")
    card = conn.execute("SELECT payload FROM cards WHERE case_id = 'K-1077' AND kind = 'low_conf_contact'").fetchone()
    assert "possible_redirection_fraud" in card["payload"]


def test_case_6_distress_goes_to_review_not_pressure(agent):
    conn, _ = agent
    assert state(conn, "K-1089")[2] is True
    assert "distress_review" in cards(conn, "K-1089")
    intents = {r["intent"] for r in conn.execute("SELECT intent FROM messages WHERE case_id = 'K-1089'")}
    assert intents == {"neutral_question"}


def no_model(*_):
    raise llm.LLMUnavailable("no model in this test")


def test_without_a_model_nothing_is_decided_on_the_models_word():
    with llm.use(no_model):  # as with no keys and no cache: every diagnosis caps at 0.6
        conn, _ = replay("llm")
    for case_id in ("K-1041", "K-1052", "K-882", "K-1060", "K-1077", "K-1089"):
        _, confidence, review = state(conn, case_id)
        assert confidence <= 0.6 and review, case_id
    assert not conn.execute("SELECT 1 FROM allocations WHERE status = 'confirmed'").fetchone()


def test_keyword_mode_reaches_the_same_six_outcomes():
    conn, _ = replay("keyword")
    assert [state(conn, c)[0] for c in ("K-1041", "K-1052", "K-882", "K-1060", "K-1077", "K-1089")] == [
        "PAPERWORK", "DISPUTE", "CASH_CONSTRAINT", "PAID_UNMATCHED", "SILENT_UNKNOWN", "SILENT_UNKNOWN"]
