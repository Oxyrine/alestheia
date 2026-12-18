"""Build one eval case into a fresh in-memory database, through the same ingestion and engine as the demo.

Case file format (eval/cases/<set>/*.json; documented in eval/README.md):
    id, template, tags, now, customer, invoices, case_invoice, contacts, history[], inputs[], labels

`history` is what was already in the supplier's files (backfilled: it wakes nothing). `inputs` arrive in order,
each followed by a dispatch and an outbox flush at its own time. An `advance` input moves the clock, scans for
deadlines and dispatches. The labels describe what happens in the last phase: after the last `advance`, or the
whole run if there is none.
"""
import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from dlra import extract, loader, outbox, reconstruct, scheduler, service
from dlra.db import connect, new_id
from dlra.models import Evidence, EvidenceStatus, Promise

ROOT = Path(__file__).resolve().parent


class Clock:
    def __init__(self, now: datetime):
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@dataclass
class Built:
    conn: object
    case_id: str
    clock: Clock
    report: reconstruct.Report
    sent: list = field(default_factory=list)
    phase_start_messages: set = field(default_factory=set)
    phase_start_cards: set = field(default_factory=set)


def load_cases(set_name: str) -> list[dict]:
    folder = ROOT / "cases" / set_name
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.json"))]


def _seed(conn, case: dict) -> str:
    c = case["customer"]
    conn.execute(
        "INSERT INTO customers (id, canonical_name, gstin, entity_type, tds_rate_bp, tds_basis, payment_history) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (c["id"], c["canonical_name"], c.get("gstin"), c.get("entity_type", "company"), c.get("tds_rate_bp"),
         c.get("tds_basis", "none"), json.dumps(c.get("payment_history", {}))),
    )
    for i, contact in enumerate(case["contacts"]):
        conn.execute("INSERT INTO contacts (id, customer_id, email, source, status) VALUES (?, ?, ?, ?, 'unverified')",
                     (f"CT-{c['id']}-{i}", c["id"], contact["email"], contact.get("source", "ledger")))
    for inv in case["invoices"]:
        conn.execute(
            "INSERT INTO invoices (id, number, customer_id, po_number, issue_date, due_date, taxable_paise, gst_paise, "
            "gross_paise, credit_note_paise) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (inv["number"], inv["number"], c["id"], inv.get("po_number"), inv["issue_date"], inv["due_date"],
             inv["taxable_paise"], inv["gst_paise"], inv["gross_paise"], inv.get("credit_note_paise", 0)),
        )
    number = case["case_invoice"]
    case_id = reconstruct.case_id_for(number)
    conn.execute("INSERT INTO cases (id, invoice_id) VALUES (?, ?)", (case_id, number))
    inv = next(i for i in case["invoices"] if i["number"] == number)
    issued = reconstruct._local(date.fromisoformat(inv["issue_date"]))
    service.record_input(conn, "evidence_changed", "ledger", f"ledger:{number}", case_id, [Evidence(
        id=new_id("EV"), case_id=case_id, source_type="ledger", source_ref="ledger:eval", ts=issued,
        field="invoice_record", claim=f"{number} open in the ledger, due {inv['due_date']}",
        value={"gross_paise": inv["gross_paise"]}, status=EvidenceStatus.VERIFIED,
    )], now=issued)
    return case_id


def _email(item: dict) -> extract.Email:
    return extract.Email(message_id=item.get("message_id") or f"<{new_id('M')}@eval.example>",
                         sender=item["from"].casefold(), sender_name=item.get("name", ""),
                         sent=datetime.fromisoformat(item["date"]), subject=item.get("subject", ""),
                         body=item["body"],
                         # a case email stands for mail our server received and authenticated, unless it says otherwise
                         authenticated=item.get("authenticated", True))


def _apply(b: Built, item: dict, mode: str) -> None:
    conn, kind = b.conn, item["kind"]
    if kind == "email":
        reconstruct.ingest_email(conn, _email(item), mode, b.report, today=b.clock.now.date())
    elif kind == "pdf":
        reconstruct.ingest_pdf(conn, item["name"], item["text"], mode, datetime.fromisoformat(item["date"]), b.report)
        reconstruct.link_po_documents(conn, datetime.fromisoformat(item["date"]), b.report)
    elif kind == "bank_line":
        reconstruct.ingest_bank_line(conn, date.fromisoformat(item["date"]), item["amount_paise"], item["narration"],
                                     item.get("payer", ""), item.get("ref", ""), b.report, now=b.clock.now)
    elif kind == "buyer_report":
        reconstruct.ingest_buyer_report(conn, b.case_id, item, b.report)
    elif kind == "signal":
        reconstruct.ingest_signal(conn, item["provider"], {**item["data"], "case": b.case_id}, b.report)
    elif kind == "queued_reminder":
        reconstruct.queue_age_based_reminder(conn, b.case_id)
    elif kind == "promise":
        promise = Promise.model_validate(item["promise"])
        conn.execute("INSERT INTO promises (id, case_id, data, status, baseline_paise) VALUES (?, ?, ?, ?, ?)",
                     (promise.id, b.case_id, promise.model_dump_json(), promise.status, item.get("baseline_paise", 0)))
    elif kind == "confirmed_payment":  # a payment the supplier already confirmed against invoices
        pay = item["payment"]
        key = f"eval-confirmed:{pay['id']}"
        conn.execute(
            "INSERT INTO payments (id, utr, amount_paise, value_date, narration, payer_name, source, dedup_key) "
            "VALUES (?, ?, ?, ?, ?, ?, 'bank', ?)",
            (pay["id"], pay.get("utr"), pay["amount_paise"], pay["value_date"], pay.get("narration", ""),
             pay.get("payer", ""), key),
        )
        for n, line in enumerate(item["lines"]):
            conn.execute(
                "INSERT INTO allocations (id, payment_id, invoice_id, candidate, amount_paise, tds_reported_paise, "
                "tds_evidenced_paise, confidence, status) VALUES (?, ?, ?, ?, ?, ?, ?, 1.0, 'confirmed')",
                (f"ALC-{pay['id']}-{n}", pay["id"], line["invoice"], 0, line["amount_paise"],
                 line.get("tds_paise", 0), line.get("tds_evidenced_paise", 0)),
            )
    elif kind == "wake":
        service.record_input(conn, "evidence_changed", "eval", f"wake:{new_id('W')}", b.case_id, [],
                             now=b.clock.now)
    else:
        raise ValueError(f"unknown input kind {kind}")


def build(case: dict, deps_for, mode: str) -> tuple[Built, service.Deps]:
    """deps_for(clock) -> service.Deps. Runs the whole case; returns the database to inspect."""
    conn = connect(":memory:")
    clock = Clock(datetime.fromisoformat(case["now"]))
    deps = deps_for(clock)
    report = reconstruct.Report()
    built = Built(conn, _seed(conn, case), clock, report)
    for item in case.get("history", []):
        _apply(built, item, mode)
    reconstruct.mark_history_processed(conn)

    inputs = list(case.get("inputs", []))
    if not any(i["kind"] in ("email", "bank_line", "buyer_report", "signal", "wake") for i in inputs):
        inputs.append({"kind": "wake"})
    last_advance = max((n for n, i in enumerate(inputs) if i["kind"] == "advance"), default=-1)

    def step() -> None:
        service.dispatch(conn, deps, clock.now)
        outbox.flush(conn, deps.policy, clock.now, lambda *m: built.sent.append(m))

    if last_advance < 0:
        clock.now = datetime.fromisoformat(case.get("start") or case["now"])
    for n, item in enumerate(inputs):
        if n == last_advance:
            built.phase_start_messages = {r["id"] for r in conn.execute("SELECT id FROM messages")}
            built.phase_start_cards = {r["id"] for r in conn.execute("SELECT id FROM cards")}
        if item["kind"] == "advance":
            clock.now = datetime.fromisoformat(item["to"])
            scheduler.scan_deadlines(conn, deps.policy, clock.now)
            step()
            continue
        if "at" in item:
            clock.now = datetime.fromisoformat(item["at"])
        _apply(built, item, mode)
        step()
    clock.now = datetime.fromisoformat(case["now"])
    # by `now` the production scheduler has scanned deadlines many times; anything that fell due has fired
    if scheduler.scan_deadlines(conn, deps.policy, clock.now):
        step()
    return built, deps


def snapshot(b: Built) -> dict:
    """Everything the metrics need, as plain data."""
    conn, case_id = b.conn, b.case_id
    case = conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
    diagnosis = json.loads(case["diagnosis"]) if case["diagnosis"] else {}
    contacts = {r["id"]: r for r in conn.execute("SELECT * FROM contacts")}
    bundle = loader.load_bundle(conn, case_id, b.clock.now)
    status = {c.id: str(c.status) for c in bundle.contacts}
    messages = []
    for m in conn.execute("SELECT * FROM messages WHERE case_id = ? ORDER BY rowid", (case_id,)):
        messages.append({
            "id": m["id"], "action": m["action"], "intent": (m["intent"] or "").split(":")[0], "status": m["status"],
            "rule_id": m["rule_id"], "text": f"{m['subject']}\n{m['body']}", "facts_text": m["facts_text"] or "",
            "contact_status": status.get(m["contact_id"], "missing"),
            "contact_email": contacts[m["contact_id"]]["email"] if m["contact_id"] in contacts else "",
            "in_phase": m["id"] not in b.phase_start_messages,
        })
    cards = [{"kind": c["kind"], "rule_id": c["rule_id"], "in_phase": c["id"] not in b.phase_start_cards}
             for c in conn.execute("SELECT * FROM cards WHERE case_id = ? ORDER BY rowid", (case_id,))]
    decisions = [dict(d) for d in conn.execute(
        "SELECT action, allowed, outcome, rule_id, probe FROM decisions WHERE case_id = ? AND run_id = "
        "(SELECT id FROM runs WHERE case_id = ? ORDER BY rowid DESC LIMIT 1)", (case_id, case_id))]
    allocations = {}  # what this run posted; payments confirmed during setup are prefixed SETUP-
    for a in conn.execute("SELECT * FROM allocations WHERE status = 'confirmed' AND payment_id NOT LIKE 'SETUP-%'"):
        allocations[a["invoice_id"]] = allocations.get(a["invoice_id"], 0) + a["amount_paise"]
    promise = bundle.promise
    return {
        "state": diagnosis.get("state"), "final_state": case["state"], "confidence": case["diagnosis_confidence"],
        "llm_confidence": diagnosis.get("llm_confidence"), "under_review": bool(case["under_review"]),
        "safe_pause": bool(case["safe_pause_until"]), "messages": messages, "cards": cards, "decisions": decisions,
        "allocation": allocations,
        "promise": None if promise is None else {
            "amounts": [i.amount_paise for i in promise.installments],
            "due_text": [i.due_text for i in promise.installments],
            "date_status": sorted({str(i.date_status) for i in promise.installments}),
            "conditions": promise.concessions, "status": str(promise.status),
            "inferred": list(promise.inferred), "buyer_confirmed": promise.buyer_confirmed,
        },
        "dispute_open": bundle.facts.dispute_open, "payment_reported": bundle.facts.payment_reported,
        "ungrounded": {"tags": dict(b.report.tags), "dropped": dict(b.report.dropped)},
    }


def days_overdue(case: dict) -> int:
    inv = next(i for i in case["invoices"] if i["number"] == case["case_invoice"])
    return (datetime.fromisoformat(case["now"]).date() - date.fromisoformat(inv["due_date"])).days


def deadline_after(now: datetime, days: int) -> str:
    return (now + timedelta(days=days)).isoformat()

