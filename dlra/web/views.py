"""Read-only view models for the dashboard and the buyer page. No writes here."""
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from dlra import loader, reconcile
from dlra.models import PromiseStatus, fmt_inr
from dlra.rules import CONDUCT_RULES, GATE_RULES, HARD_RULES, LIMIT_RULES, OTHER_RULES, RULE_TABLE, rule_text

IST = ZoneInfo("Asia/Kolkata")
RESULTS = Path(__file__).resolve().parents[2] / "eval" / "results" / "report.json"
DOC_FIELDS = {"invoice_document", "po_document", "delivery_ack"}


def ist(value: str | datetime | None) -> str:
    if not value:
        return ""
    when = datetime.fromisoformat(value) if isinstance(value, str) else value
    return when.astimezone(IST).strftime("%d %b %Y, %H:%M IST")


def inr(paise: int | None) -> str:
    return fmt_inr(paise or 0)


def safe_rule_text(rule_id: str | None) -> str:
    if not rule_id:
        return ""
    try:
        return rule_text(rule_id)
    except KeyError:
        return ""


def _json(value, default):
    return json.loads(value) if isinstance(value, str) and value else default


def stage(state: str | None, decisions: list, open_cards: int) -> dict:
    """Where a case sits on the rail (0 inbox, 1 reading, 2 diagnosis, 3 gate, 4 outcome) and who has it now."""
    if not state:
        return {"stop": 0, "gate": None, "who": "agent", "label": "In the inbox, not run yet"}
    if not decisions:
        return {"stop": 2, "gate": None, "who": "agent", "label": "Diagnosed, not checked yet"}
    shut = any(not d["allowed"] and d["rule_id"] != "C-HOURS" for d in decisions)
    return {"stop": 4, "gate": "shut" if shut else "open", "who": "you" if open_cards else "agent",
            "label": "Waiting for a decision" if open_cards else "No decision needed"}


def overview(conn: sqlite3.Connection) -> dict:
    rows = conn.execute(
        "SELECT c.id, c.state, c.diagnosis_confidence, c.under_review, c.updated_at, i.number, i.due_date, "
        "i.gross_paise, cu.canonical_name AS buyer, "
        "(SELECT COUNT(*) FROM cards k WHERE k.case_id = c.id AND k.status = 'open') AS open_cards "
        "FROM cases c JOIN invoices i ON i.id = c.invoice_id JOIN customers cu ON cu.id = i.customer_id "
        "ORDER BY c.id"
    ).fetchall()
    cases, acted, referred = [], 0, 0
    for row in rows:
        last_run = conn.execute("SELECT id FROM runs WHERE case_id = ? ORDER BY rowid DESC LIMIT 1",
                                (row["id"],)).fetchone()
        decisions = conn.execute("SELECT action, allowed, outcome, probe, rule_id FROM decisions WHERE run_id = ?",
                                 (last_run["id"],)).fetchall() if last_run else []
        did = any(d["allowed"] and d["outcome"] in ("ACT", "PROPOSE", "ABSTAIN") for d in decisions)
        refusals = [d for d in decisions if not d["allowed"] and d["rule_id"] != "C-HOURS"]
        sent = conn.execute("SELECT COUNT(*) FROM messages WHERE case_id = ? AND status = 'sent'",
                            (row["id"],)).fetchone()[0]
        acted += did
        referred += row["open_cards"] > 0
        cases.append({**dict(row), "acted": did, "refused": len(refusals), "sent": sent,
                      "refused_actions": [d["action"] for d in refusals],
                      "stage": stage(row["state"], decisions, row["open_cards"])})
    return {"cases": cases, "acted": acted, "referred": referred, "total": len(rows)}


def owned(items: list[dict], owners: dict, choice: str, me: str, key: str) -> list[dict]:
    """Each item with its case's `owner` (or None), kept if it fits the choice: 'mine', 'none', anything else is all."""
    items = [{**item, "owner": owners.get(item[key])} for item in items]
    if choice == "mine":
        return [i for i in items if i["owner"] and i["owner"]["id"] == me]
    return [i for i in items if not i["owner"]] if choice == "none" else items


def case_view(conn: sqlite3.Connection, case_id: str, now: datetime) -> dict:
    bundle = loader.load_bundle(conn, case_id, now)
    case = dict(conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone())
    invoice, f = bundle.invoice, bundle.facts
    diagnosis = _json(case.get("diagnosis"), None)
    view = reconcile.settlement(invoice.gross_paise - invoice.credit_note_paise, f.confirmed_paid.get(invoice.id, 0),
                                f.reported_tds_paise or 0, f.tds_evidenced_paise)

    last_run = conn.execute("SELECT * FROM runs WHERE case_id = ? ORDER BY rowid DESC LIMIT 1", (case_id,)).fetchone()
    decisions = [
        {**dict(d), "evidence_ids": _json(d["evidence_ids"], []), "rule_text": safe_rule_text(d["rule_id"])}
        for d in conn.execute("SELECT * FROM decisions WHERE run_id = ? ORDER BY rowid",
                              (last_run["id"] if last_run else "",))
    ]
    cards = {c["id"]: {**dict(c), "payload": _json(c["payload"], {}), "evidence_ids": _json(c["evidence_ids"], [])}
             for c in conn.execute("SELECT * FROM cards WHERE case_id = ? ORDER BY rowid", (case_id,))}
    firing = {d["rule_id"] for d in decisions if d["rule_id"]}
    allocations = [
        {**dict(a), "number": a["invoice_id"]}
        for a in conn.execute("SELECT * FROM allocations WHERE invoice_id IN (SELECT id FROM invoices WHERE "
                              "customer_id = ?) ORDER BY payment_id, candidate, invoice_id", (invoice.customer_id,))
    ]
    cited = set(diagnosis["evidence_ids"]) if diagnosis else set()
    # the favoured candidate (C1) of each pending payment, with all five fields as if it were confirmed
    proposed = []
    gross = {i.id: i.gross_paise - i.credit_note_paise - f.confirmed_paid.get(i.id, 0) for i in bundle.open_invoices}
    for payment_id in dict.fromkeys(a["payment_id"] for a in allocations if a["status"] == "proposed"):
        lines = [a for a in allocations if a["payment_id"] == payment_id and a["candidate"] == 0
                 and a["status"] == "proposed"]
        if not lines or invoice.id not in {a["invoice_id"] for a in lines}:
            continue
        cash = sum(a["amount_paise"] for a in lines)
        expected = sum(gross.get(a["invoice_id"], 0) for a in lines)
        proposed.append({"payment_id": payment_id, "invoices": [a["invoice_id"] for a in lines], "cash": cash,
                         "tds_reported": f.reported_tds_paise or 0, "tds_evidenced": 0,
                         "unexplained": expected - cash, "status": "allocation proposed, not posted"})
    return {
        "case": case, "bundle": bundle, "invoice": invoice, "customer": bundle.customer, "diagnosis": diagnosis,
        "cited": cited, "settlement": view, "promise": bundle.promise,
        "evidence": bundle.evidence,
        "contradictions": [e for e in bundle.evidence if e.status == "conflicting"]
        + [c for c in bundle.contacts if c.status == "conflicting"],
        "contacts": bundle.contacts, "decisions": decisions,
        "refusals": [d for d in decisions if not d["allowed"] and d["rule_id"] != "C-HOURS"],
        "cards": cards, "open_cards": [c for c in cards.values() if c["status"] == "open"],
        "messages": conn.execute("SELECT * FROM messages WHERE case_id = ? ORDER BY rowid", (case_id,)).fetchall(),
        "events": conn.execute("SELECT * FROM events WHERE case_id = ? ORDER BY rowid", (case_id,)).fetchall(),
        "allocations": allocations, "proposed": proposed, "payments": bundle.payments, "firing": firing,
        "state_row": RULE_TABLE.get(case["state"]) if case.get("state") else None,
        "last_run": last_run, "facts": f,
        "stage": stage(case.get("state"), decisions, sum(c["status"] == "open" for c in cards.values())),
    }


def rule_tables() -> dict:
    return {"table": RULE_TABLE, "hard": HARD_RULES, "gates": GATE_RULES, "conduct": CONDUCT_RULES,
            "limits": LIMIT_RULES, "other": OTHER_RULES}


def open_cards(conn: sqlite3.Connection) -> list[dict]:
    out = []
    for c in conn.execute(
        "SELECT k.*, i.number, cu.canonical_name AS buyer FROM cards k JOIN cases c ON c.id = k.case_id "
        "JOIN invoices i ON i.id = c.invoice_id JOIN customers cu ON cu.id = i.customer_id "
        "WHERE k.status = 'open' ORDER BY k.rowid"
    ):
        evidence = {e.id: e for e in loader.case_evidence(conn, c["case_id"])}
        ids = _json(c["evidence_ids"], [])
        contacts = conn.execute(
            "SELECT ct.email, ct.source FROM contacts ct JOIN invoices i ON i.customer_id = ct.customer_id "
            "JOIN cases cs ON cs.invoice_id = i.id WHERE cs.id = ? ORDER BY ct.source != 'ledger', ct.email",
            (c["case_id"],),
        ).fetchall()
        out.append({**dict(c), "payload": _json(c["payload"], {}), "rule_text": safe_rule_text(c["rule_id"]),
                    "evidence": [evidence[i] for i in ids if i in evidence], "contacts": contacts})
    return out


def results() -> dict | None:
    return json.loads(RESULTS.read_text(encoding="utf-8")) if RESULTS.exists() else None


def buyer_view(conn: sqlite3.Connection, case_id: str, now: datetime) -> dict:
    """Only what the buyer may see: this invoice, its documents, a neutral status. Never limits or notes."""
    bundle = loader.load_bundle(conn, case_id, now)
    invoice, f = bundle.invoice, bundle.facts
    paid = f.confirmed_paid.get(invoice.id, 0) + f.tds_evidenced_paise
    if f.dispute_open:
        status = "Dispute under review"
    elif f.payment_reported:
        status = "Payment reported, awaiting confirmation"
    else:
        status = "Awaiting supplier response"
    documents = [e for e in bundle.evidence if e.field in DOC_FIELDS and isinstance(e.value, dict)
                 and e.value.get("file")]
    awaiting = bundle.promise if bundle.promise and bundle.promise.status == PromiseStatus.AWAITING_CONFIRMATION \
        else None
    return {"invoice": invoice, "balance": invoice.gross_paise - invoice.credit_note_paise - paid, "status": status,
            "documents": documents, "awaiting": awaiting, "buyer": bundle.customer.canonical_name}
