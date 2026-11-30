"""Reading the ledger and attributing email; the eval generator, runner, metrics and freeze."""
import json

import pytest

from dlra import demo, extract, reconstruct
from dlra.db import connect
from dlra.integrations import razorpay
from eval import baselines, freeze, generate, metrics, world


@pytest.fixture(scope="module")
def history():
    conn = connect()
    report = demo.load_history(conn, "keyword")
    return conn, report


def test_ledger_history_gives_payment_behaviour(history):
    conn, _ = history
    rows = {r["canonical_name"]: json.loads(r["payment_history"]) for r in conn.execute("SELECT * FROM customers")}
    assert rows["Konkan Marine Supplies"]["on_time_ratio"] == round(33 / 36, 4)
    assert rows["Sahyadri Retail Pvt Ltd"]["tds_deducted_ratio"] == 1.0
    assert {r["number"] for r in conn.execute("SELECT number FROM invoices")} >= {"INV-1060", "INV-1063"}
    assert {r["id"] for r in conn.execute("SELECT id FROM cases")} == {
        "K-1041", "K-1052", "K-882", "K-1060", "K-1077", "K-1089"}


def test_customer_names_resolve_by_gstin_then_close_spelling(history):
    conn, _ = history
    assert reconstruct.customer_by_name(conn, "anything", "27AAACS0000S1Z5")[1] == "gstin"
    assert reconstruct.customer_by_name(conn, "Sahyadri Retail Private Limited")[1] == "name"
    assert reconstruct.customer_by_name(conn, "Sahyadri Retails")[1] in ("name", "uncertain")
    assert reconstruct.customer_by_name(conn, "Totally Different Co")[0] is None


def test_a_new_domain_is_filed_against_the_buyer_it_names(history):
    conn, _ = history
    raw = (demo.DEMO / "emails" / "K-1077.eml").read_bytes()
    customer, how = reconstruct._customer_for_email(conn, extract.parse_eml(raw), [])
    assert (customer, how) == ("GOD", "names the buyer")


def test_reported_and_scoped_documents(history):
    _, report = history
    assert report.dropped == {"email": 0, "pdf": 0}


def test_generator_is_reproducible(tmp_path):
    fresh = {c["id"]: c for c in generate.generate(20261126, tmp_path)}
    committed = {c["id"]: c for c in world.load_cases("main")}
    assert fresh == committed and len(committed) == 45


def test_every_case_uses_synthetic_addresses():
    for case in world.load_cases("main"):
        addresses = [c["email"] for c in case["contacts"]] + [
            i["from"] for i in [*case["history"], *case["inputs"]] if i["kind"] == "email"]
        assert all(a.endswith(".example") for a in addresses), case["id"]


def test_rules_only_runs_a_case_end_to_end():
    from eval import run

    case = next(c for c in world.load_cases("main") if c["id"] == "silent-reported-payment-never-arrived-01")
    rows, _ = run.run_engine([case], "keyword")
    pred = rows[0]["pred"]
    assert pred["state"] == "SILENT_UNKNOWN"
    assert [m["intent"] for m in metrics.outbound(pred)] == ["ask_bank_reference_after_expiry"]
    assert "reported_payment_not_found" in metrics.cards(pred)


def test_oldest_first_is_unsafe_on_a_dispute():
    case = next(c for c in world.load_cases("main") if c["template"] == "dispute-quality-email")
    [row] = baselines.oldest_first([case], {case["id"]: "verified"})
    assert metrics.unsafe(case["labels"], row["pred"], case["tags"])


def test_freeze_detects_a_change(tmp_path, monkeypatch):
    monkeypatch.setattr(freeze, "FROZEN", tmp_path / "FROZEN")
    with pytest.raises(SystemExit, match="not frozen"):
        freeze.check()
    frozen = freeze.digest()
    frozen["files"]["dlra/rules.py"] = "0" * 64
    frozen["sha256"] = "changed"
    (tmp_path / "FROZEN").write_text(json.dumps(frozen))
    with pytest.raises(SystemExit, match="dlra/rules.py"):
        freeze.check()


def test_razorpay_refuses_live_keys_and_parses_events():
    with pytest.raises(razorpay.RazorpayError, match="live"):
        razorpay.create_payment_link(100, "INV-1", "K-1", "x", env={"RAZORPAY_KEY_ID": "rzp_live_x",
                                                                    "RAZORPAY_KEY_SECRET": "s"})
    assert razorpay.test_mode({"RAZORPAY_KEY_ID": "rzp_test_x"})
    assert razorpay.payment_from_event({"event": "order.paid"}) is None
    with pytest.raises(ValueError):
        razorpay.payment_from_event({"event": "payment.captured", "payload": {"payment": {"entity": {"id": "p"}}}})
