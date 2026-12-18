"""Cross-source reconstruction: ledger, PDFs, emails, bank lines, buyer reports and public signals become cases,
contacts, payments and evidence rows. Every input goes in through service.record_input / record_payment, so it is
a deduplicated event first.

Evidence fields written here (the engine-facing ones are listed in loader.py):
    invoice_record, po_number (value None = verified absence), po_on_file, invoice_document, po_document,
    delivery_ack, dispute, paperwork_gap, promise_proposal, promise_confirmation, payment_report, cash_shortage,
    debt_ack, contact_change, opt_out, reply_from, distress_signal, public_contact, ungrounded_extraction.

Only grounded extraction tags are written under engine-facing fields. Dropped tags are kept as
`ungrounded_extraction` so the case file shows them, but nothing reads that field.
"""
import csv
import difflib
import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from dlra import events, extract, reconcile, service
from dlra.db import new_id
from dlra.models import Evidence, EvidenceStatus, Payment, fmt_inr

IST = ZoneInfo("Asia/Kolkata")
DEMO = Path(__file__).resolve().parent.parent / "data" / "demo"
GSTIN = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][A-Z0-9]Z[A-Z0-9]\b")
V, U, C = EvidenceStatus.VERIFIED, EvidenceStatus.UNVERIFIED, EvidenceStatus.CONFLICTING


@dataclass
class Report:
    """What an ingestion step did, for the CLI and the eval's ungrounded-extraction rate."""
    events: int = 0
    duplicates: int = 0
    tags: dict[str, int] = field(default_factory=lambda: {"email": 0, "pdf": 0})
    dropped: dict[str, int] = field(default_factory=lambda: {"email": 0, "pdf": 0})
    notes: list[str] = field(default_factory=list)

    def count(self, event) -> None:
        if event is None:
            self.duplicates += 1
        else:
            self.events += 1


def case_id_for(number: str) -> str:
    return "K-" + re.sub(r"^INV[-/ ]?", "", number)


def _ev(case_id: str, source_type: str, source_ref: str, ts: datetime, field_name: str, claim: str, value=None,
        status=U, confidence: float = 1.0) -> Evidence:
    return Evidence(id=new_id("EV"), case_id=case_id, source_type=source_type, source_ref=source_ref, ts=ts,
                    field=field_name, claim=claim, value=value, status=status, confidence=confidence)


def _local(day: date | datetime) -> datetime:
    if isinstance(day, datetime):
        return day if day.tzinfo else day.replace(tzinfo=IST)
    return datetime.combine(day, time(10, 0), IST)


# --- customers and names ----------------------------------------------------------


def _customers(conn) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM customers ORDER BY id").fetchall()


def customer_by_name(conn, name: str, gstin: str | None = None) -> tuple[str | None, str]:
    """(customer id, how). GSTIN exact wins; else names at >= 0.92 are the same buyer; 0.80 to 0.92 is flagged."""
    rows = _customers(conn)
    if gstin:
        for row in rows:
            if row["gstin"] and row["gstin"] == gstin:
                return row["id"], "gstin"
    wanted = reconcile.normalise_name(name)
    best, score = None, 0.0
    for row in rows:
        for candidate in [row["canonical_name"], *json.loads(row["aliases"] or "[]")]:
            ratio = difflib.SequenceMatcher(None, wanted, reconcile.normalise_name(candidate)).ratio()
            if ratio > score:
                best, score = row["id"], ratio
    if score >= 0.92:
        return best, "name"
    if score >= 0.80:
        return best, "uncertain"
    return None, "none"


def _new_customer_id(conn, name: str) -> str:
    stem = re.sub(r"[^A-Z]", "", reconcile.normalise_name(name).upper())[:3] or "CUS"
    taken = {r["id"] for r in _customers(conn)}
    cid, n = stem, 2
    while cid in taken:
        cid, n = f"{stem}{n}", n + 1
    return cid


# --- the ledger ---------------------------------------------------------------------


def _sheet(book, name: str) -> list[dict]:
    rows = book[name].iter_rows(values_only=True)
    header = next(rows)
    return [dict(zip(header, row, strict=True)) for row in rows if any(v is not None for v in row)]


def _day(value) -> date:
    return value.date() if isinstance(value, datetime) else date.fromisoformat(str(value)[:10])


def _paise(value) -> int:
    return round(float(value or 0) * 100)


def load_ledger(conn: sqlite3.Connection, path: Path, case_numbers: set[str] | None = None) -> Report:
    """Tally-style export: Vouchers (Sales, Receipt, Journal, Credit Note) and Party Master.

    Only open invoices go into `invoices`; settled ones feed each buyer's payment history.
    One case per open invoice, or only those whose number is in `case_numbers`.
    """
    from openpyxl import load_workbook  # ingestion only

    report = Report()
    book = load_workbook(path, read_only=True, data_only=True)
    vouchers, parties = _sheet(book, "Vouchers"), _sheet(book, "Party Master")
    source = f"ledger:{path.name}"

    ids = {}
    for party in parties:
        cid, how = customer_by_name(conn, party["Party Name"], party.get("GSTIN"))
        if cid is None:
            cid = _new_customer_id(conn, party["Party Name"])
            rate = party.get("TDS Rate (bp)")
            conn.execute(
                "INSERT INTO customers (id, canonical_name, gstin, entity_type, tds_rate_bp, tds_basis) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (cid, party["Party Name"], party.get("GSTIN"),
                 "company" if re.search(r"\b(pvt|ltd|limited|llp)\b", party["Party Name"], re.IGNORECASE) else "firm",
                 None if rate in (None, "") else int(rate), party.get("TDS Basis") or "none"),
            )
        elif how in ("name", "gstin"):
            row = conn.execute("SELECT canonical_name, aliases FROM customers WHERE id = ?", (cid,)).fetchone()
            aliases = set(json.loads(row["aliases"] or "[]"))
            if party["Party Name"] != row["canonical_name"]:
                aliases.add(party["Party Name"])
                conn.execute("UPDATE customers SET aliases = ? WHERE id = ?", (json.dumps(sorted(aliases)), cid))
        ids[party["Party Name"]] = cid
        if party.get("Email") and not conn.execute(
            "SELECT 1 FROM contacts WHERE customer_id = ? AND lower(email) = lower(?) AND source = 'ledger'",
            (cid, party["Email"]),
        ).fetchone():
            conn.execute(
                "INSERT INTO contacts (id, customer_id, name, email, source, status) VALUES (?, ?, ?, ?, 'ledger', "
                "'unverified')", (f"CT-{cid}-{new_id('L')[-6:]}", cid, party["Party Name"], party["Email"]),
            )

    by_number = {v["Voucher No."]: v for v in vouchers}
    sales = [v for v in vouchers if v["Voucher Type"] == "Sales"]
    credit = {}
    for v in vouchers:
        if v["Voucher Type"] == "Credit Note" and v.get("Ref (PO)"):
            credit[v["Ref (PO)"]] = credit.get(v["Ref (PO)"], 0) + _paise(v["Credit"])

    history: dict[str, list[tuple[int, bool]]] = {}
    for sale in sales:
        cid = ids.get(sale["Party Name"])
        if cid is None:
            cid, _ = customer_by_name(conn, sale["Party Name"], sale.get("GSTIN"))
        number = sale["Voucher No."]
        receipt = by_number.get(f"R-{number}")
        if receipt:  # settled: history only
            late = (_day(receipt["Date"]) - _day(sale["Due Date"])).days
            history.setdefault(cid, []).append((late, f"J-{number}" in by_number))
            continue
        exists = conn.execute("SELECT 1 FROM invoices WHERE number = ? AND customer_id = ?", (number, cid)).fetchone()
        if exists:
            report.duplicates += 1
            continue
        taxable, gst = _paise(sale["Taxable Value"]), _paise(sale["GST"])
        gross = _paise(sale["Debit"])
        if taxable + gst != gross:
            report.notes.append(f"{number}: taxable + GST != gross in the ledger")
        conn.execute(
            "INSERT INTO invoices (id, number, customer_id, po_number, issue_date, due_date, taxable_paise, gst_paise, "
            "gross_paise, credit_note_paise) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (number, number, cid, sale.get("Ref (PO)") or None, _day(sale["Date"]).isoformat(),
             _day(sale["Due Date"]).isoformat(), taxable, gst, gross, credit.get(number, 0)),
        )
        if case_numbers is None or number in case_numbers:
            case_id = case_id_for(number)
            conn.execute("INSERT INTO cases (id, invoice_id) VALUES (?, ?)", (case_id, number))
            claim = (f"{number}: {fmt_inr(gross)} ({fmt_inr(taxable)} + GST {fmt_inr(gst)}), due "
                     f"{_day(sale['Due Date'])}, open in the ledger")
            report.count(service.record_input(
                conn, "evidence_changed", "ledger", f"ledger:{number}:{cid}", case_id,
                [_ev(case_id, "ledger", source, _local(_day(sale["Date"])), "invoice_record", claim,
                     {"gross_paise": gross, "po": sale.get("Ref (PO)") or None}, V)],
                now=_local(_day(sale["Date"])),
            ))

    for cid, items in history.items():
        n = len(items)
        conn.execute("UPDATE customers SET payment_history = ? WHERE id = ?", (json.dumps({
            "n_payments": n,
            "on_time_ratio": round(sum(late <= 0 for late, _ in items) / n, 4),
            "avg_days_late": round(sum(max(late, 0) for late, _ in items) / n, 2),
            "tds_deducted_ratio": round(sum(tds for _, tds in items) / n, 4),
        }), cid))
    return report


# --- helpers over the database ---------------------------------------------------


def cases_of(conn, customer_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT c.id, i.number, i.id AS invoice_id FROM cases c JOIN invoices i ON i.id = c.invoice_id "
        "WHERE i.customer_id = ? ORDER BY i.due_date, i.number", (customer_id,),
    ).fetchall()


def case_for_invoice(conn, number: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT c.id, i.customer_id, i.id AS invoice_id, i.gross_paise, i.credit_note_paise, i.po_number "
        "FROM cases c JOIN invoices i ON i.id = c.invoice_id WHERE i.number = ?", (number,),
    ).fetchone()


def _add_contact(conn, customer_id: str, email: str, source: str, evidence_id: str | None = None) -> bool:
    if conn.execute(
        "SELECT 1 FROM contacts WHERE customer_id = ? AND lower(email) = lower(?) AND source = ?",
        (customer_id, email, source),
    ).fetchone():
        return False
    conn.execute(
        "INSERT INTO contacts (id, customer_id, email, source, source_evidence_id, status) "
        "VALUES (?, ?, ?, ?, ?, 'unverified')", (new_id("CT"), customer_id, email, source, evidence_id),
    )
    return True


# --- PDFs -------------------------------------------------------------------------


def ingest_pdf(conn, name: str, text: str, mode: str, now: datetime, report: Report, raw: bytes | None = None) -> None:
    fields, method = extract.extract_pdf(text, mode, conn)
    report.tags["pdf"] += 1
    ref, doc = f"pdf:{name}", fields["doc_type"]
    key = events.file_key(raw if raw is not None else text.encode())
    conf = 0.9 if method == "llm" else 0.8

    if doc == "invoice":
        number = fields["invoice_no"]["value"]
        case = case_for_invoice(conn, number) if number else None
        if case is None:
            if not conn.execute("SELECT 1 FROM invoices WHERE number = ?", (number,)).fetchone():
                report.notes.append(f"{name}: invoice {number} is not open in the ledger")
            return
        status, po, claim = extract.check_absence("po_number", text)
        po_status = C if fields.get("po_conflict") else V
        items = [
            _ev(case["id"], "pdf", ref, now, "invoice_document", f"Invoice PDF {name}", {"file": name}, V),
            _ev(case["id"], "pdf", ref, now, "po_number", f"{claim} on {number}", po, po_status, conf),
        ]
        if status != "present":
            items += _po_on_file(conn, case, now)
        report.count(service.record_input(conn, "evidence_changed", "pdf", key, case["id"], items, now=now))
    elif doc == "purchase_order":
        gstins = GSTIN.findall(text)
        buyer = next((cid for g in gstins for cid in [customer_by_name(conn, "", g)[0]] if cid), None)
        po = fields["po_no"]["value"]
        total = fields["total_rupees"]["value"]
        matched = []
        for case in cases_of(conn, buyer) if buyer else []:
            row = case_for_invoice(conn, case["number"])
            if (row["po_number"] and po and extract.normalise(row["po_number"]) == extract.normalise(po)) or (
                total and row["gross_paise"] == total * 100
            ):
                matched.append(case["id"])
        for case_id in matched:
            report.count(service.record_input(
                conn, "evidence_changed", "pdf", f"{key}:{case_id}", case_id,
                [_ev(case_id, "pdf", ref, now, "po_document", f"Purchase order {po} on file", {"file": name,
                                                                                          "po_number": po}, V)],
                now=now,
            ))
        if not matched:
            report.notes.append(f"{name}: purchase order {po} matches no open case")
    elif doc == "delivery_ack":
        number = fields["invoice_no"]["value"]
        case = case_for_invoice(conn, number) if number else None
        if case is None:
            report.notes.append(f"{name}: no open case for {number}")
            return
        remarks = fields["delivery_remarks"]
        items = [_ev(case["id"], "pdf", ref, now, "delivery_ack", f"Delivery acknowledgement {name}: "
                     f"“{remarks['value'] or 'no remarks'}”", {"file": name}, V)]
        if remarks.get("issue") in ("damaged", "short") and extract.grounded(remarks.get("quote"), text):
            reason = "quality" if remarks["issue"] == "damaged" else "quantity"
            items.append(_ev(case["id"], "pdf", ref, now, "dispute",
                             f"Delivery remark: “{remarks['quote']}”", {"reason": reason, "quote": remarks["quote"]},
                             V, conf))
        report.count(service.record_input(conn, "evidence_changed", "pdf", key, case["id"], items, now=now))
    else:
        report.notes.append(f"{name}: not a document type we read")


def _po_on_file(conn, case, now: datetime) -> list[Evidence]:
    """When the invoice lacks a PO, our own records may hold it: a matching PO document already filed."""
    rows = conn.execute(
        "SELECT value FROM evidence WHERE field = 'po_document' AND case_id = ?", (case["id"],)
    ).fetchall()
    out = []
    for row in rows:
        po = json.loads(row["value"]).get("po_number")
        if po:
            out.append(_ev(case["id"], "pdf", f"pdf:{po}", now, "po_on_file", f"{po} is on file",
                           {"po_number": po}, V))
    return out


def link_po_documents(conn, now: datetime, report: Report) -> None:
    """Run after all PDFs: an invoice read before its PO still learns the PO is on file."""
    for case in conn.execute("SELECT DISTINCT case_id FROM evidence WHERE field = 'po_number' AND value = 'null'"):
        case_id = case["case_id"]
        if conn.execute("SELECT 1 FROM evidence WHERE case_id = ? AND field = 'po_on_file'", (case_id,)).fetchone():
            continue
        row = conn.execute("SELECT id FROM cases WHERE id = ?", (case_id,)).fetchone()
        items = _po_on_file(conn, row, now)
        if items:
            report.count(service.record_input(conn, "evidence_changed", "pdf", f"po-link:{case_id}", case_id, items,
                                              now=now))


# --- email --------------------------------------------------------------------------


def _customer_for_email(conn, email: extract.Email, numbers: list[str]) -> tuple[str | None, str]:
    sender = email.sender.casefold()
    row = conn.execute("SELECT customer_id FROM contacts WHERE lower(email) = ? ORDER BY source = 'ledger' DESC",
                       (sender,)).fetchone()
    if row:
        return row["customer_id"], "known address"
    domain = sender.rsplit("@", 1)[-1]
    for row in conn.execute("SELECT customer_id, email FROM contacts WHERE source = 'ledger'"):
        if row["email"].casefold().rsplit("@", 1)[-1] == domain:
            return row["customer_id"], "same domain"
    for number in numbers:
        if case := case_for_invoice(conn, number):
            return case["customer_id"], "cites an invoice"
    words = set(re.findall(r"[a-z]{4,}", f"{sender.split('@')[0]} {email.sender_name} {email.body}".casefold()))
    for row in _customers(conn):
        first = reconcile.normalise_name(row["canonical_name"]).split(" ")[0]
        if len(first) >= 4 and first in words:
            return row["id"], "names the buyer"
    return None, "unknown sender"


_DATE_FORMATS = ("%Y-%m-%d", "%d-%b-%Y", "%d %b %Y", "%d %B %Y", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d %b, %Y")


def iso_date(text) -> str | None:
    """A date the model wrote in any common form, as YYYY-MM-DD; None when it is not a date we can read."""
    for form in _DATE_FORMATS:
        try:
            return datetime.strptime(str(text).strip(), form).date().isoformat()
        except ValueError:
            continue
    return None


def _promise_value(tag: dict, invoice_id: str) -> dict:
    parts = []
    for item in tag.get("installments") or []:
        part = {"due_text": item.get("due_text") or ""}  # no date stated: stays unresolved
        if item.get("amount_rupees") is not None:
            part["amount_paise"] = round(float(item["amount_rupees"]) * 100)
        elif item.get("share") is not None:
            part["share"] = float(item["share"])
        if item.get("split_inferred"):
            part["split_inferred"] = True
        parts.append(part)
    conditions = []
    for c in tag.get("conditions") or []:
        text, code = (c, None) if isinstance(c, str) else (c.get("text", ""), c.get("code"))
        if text:
            conditions.append({"text": text, "code": code if code not in (None, "other") else None})
    return {"invoice_ids": [invoice_id], "installments": parts, "conditions": conditions}


def _tag_evidence(tag: dict, case_id: str, invoice_id: str, ref: str, ts: datetime, sender: str,
                  confidence: float) -> Evidence | None:
    quote = tag["quote"]
    kind = tag["tag"]
    said = f"“{quote}”"
    if kind == "dispute":
        reason = tag.get("reason") if tag.get("reason") in extract.DISPUTE_REASONS else "other"
        return _ev(case_id, "email", ref, ts, "dispute", f"Buyer disputes ({reason}): {said}",
                   {"reason": reason, "quote": quote}, U, confidence)
    if kind == "paperwork_gap":
        item = tag.get("item") if tag.get("item") in extract.PAPER_ITEMS else "other"
        return _ev(case_id, "email", ref, ts, "paperwork_gap", f"Buyer cannot process without {item}: {said}",
                   {"item": item, "quote": quote}, U, confidence)
    if kind == "promise_proposal":
        return _ev(case_id, "email", ref, ts, "promise_proposal", f"Buyer proposes a schedule: {said}",
                   _promise_value(tag, invoice_id), U, confidence)
    if kind == "promise_confirmation":
        return _ev(case_id, "email", ref, ts, "promise_confirmation", f"Buyer confirms dates: {said}",
                   {"due_texts": list(tag["due_texts"]), "conditions": []}, U, confidence)
    if kind == "payment_claim":
        value = {"paid_on": iso_date(tag.get("paid_on")) or ts.date().isoformat(), "utr": tag.get("utr"),
                 "invoice_numbers": tag.get("invoice_numbers") or [], "quote": quote}
        if tag.get("amount_rupees") is not None:
            value["amount_paise"] = round(float(tag["amount_rupees"]) * 100)
        if tag.get("tds_rupees") is not None:
            value["tds_paise"] = round(float(tag["tds_rupees"]) * 100)
        return _ev(case_id, "email", ref, ts, "payment_report", f"Buyer says they paid: {said}", value, U, confidence)
    if kind in ("cash_shortage", "debt_ack", "contact_change"):
        claims = {"cash_shortage": "Buyer is short of cash", "debt_ack": "Buyer accepts the amount is owed",
                  "contact_change": "Buyer asks us to use a different address"}
        return _ev(case_id, "email", ref, ts, kind, f"{claims[kind]}: {said}",
                   {"quote": quote, "new_email": tag.get("new_email"), "from": sender}, U, confidence)
    if kind == "opt_out":
        return _ev(case_id, "email", ref, ts, "opt_out", f"Buyer asks us to stop emailing: {said}",
                   {"email": sender, "quote": quote}, U, confidence)
    return None


def ingest_email(conn, email: extract.Email, mode: str, report: Report, today: date | None = None) -> list[str]:
    """Returns the case ids the email was filed against."""
    ts = email.sent.astimezone(IST)
    today = today or ts.date()
    known = [r["number"] for r in conn.execute("SELECT number FROM invoices")]
    numbers = extract.invoice_numbers(f"{email.subject} {email.body}", known)
    customer_id, how = _customer_for_email(conn, email, numbers)
    if customer_id is None:
        report.notes.append(f"{email.message_id}: {how}, not filed")
        return []
    cases = cases_of(conn, customer_id)
    cited = [c for c in cases if c["number"] in numbers]
    targets = cited or cases
    if not targets:
        report.notes.append(f"{email.message_id}: buyer has no open case")
        return []

    open_numbers = [c["number"] for c in cases]
    result = extract.extract_email(email, open_numbers, today, mode, conn)
    report.tags["email"] += result.total
    report.dropped["email"] += len(result.dropped)
    confidence = {"llm": 0.9, "keyword": 0.8}.get(result.method, 0.6)

    ledger = {r["email"].casefold() for r in conn.execute(
        "SELECT email FROM contacts WHERE customer_id = ? AND source = 'ledger'", (customer_id,))}
    new_addresses = set()
    if email.sender not in ledger:
        new_addresses.add(email.sender)
    for tag in result.tags:
        if tag["tag"] == "contact_change" and tag.get("new_email") and extract.grounded(tag["new_email"], email.body):
            new_addresses.add(tag["new_email"].casefold())

    ref = f"email:{email.message_id}"
    for case in targets:
        items = []
        if email.sender in ledger:  # only a reply our mail server authenticated can verify the address
            items.append(_ev(case["id"], "email", ref, ts, "reply_from",
                             f"Buyer wrote from {email.sender}" if email.authenticated
                             else f"Mail claims to be from {email.sender}, but the sender was not authenticated",
                             {"email": email.sender, "authenticated": email.authenticated},
                             V if email.authenticated else U))
        for tag in result.tags:
            if item := _tag_evidence(tag, case["id"], case["invoice_id"], ref, ts, email.sender, confidence):
                items.append(item)
        for tag in result.dropped:
            items.append(_ev(case["id"], "email", ref, ts, "ungrounded_extraction",
                             f"ungrounded extraction dropped: {tag.get('why', '')}", tag, U, 0.0))
        if len(items) == (1 if email.sender in ledger else 0):
            items.append(_ev(case["id"], "email", ref, ts, "email_received", f"Email: “{email.subject}”",
                             {"subject": email.subject}, U))
        key = events.email_key(email.message_id) + (f"#{case['id']}" if len(targets) > 1 else "")
        report.count(service.record_input(conn, "email_received", "email", key, case["id"], items,
                                          payload={"message_id": email.message_id, "from": email.sender}, now=ts))
        for address in new_addresses:
            _add_contact(conn, customer_id, address, "email", items[0].id if items else None)
    return [c["id"] for c in targets]


# --- payments, buyer reports, signals --------------------------------------------


def ingest_bank_csv(conn, path: Path, report: Report) -> None:
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if not row.get("Deposit"):
                continue
            ingest_bank_line(conn, date.fromisoformat(row["Date"]), _paise(row["Deposit"]), row["Narration"],
                             row.get("Remitter", ""), row.get("Chq/Ref No", ""), report)


def ingest_bank_line(conn, value_date: date, amount_paise: int, narration: str, payer: str, ref: str,
                     report: Report, now: datetime | None = None) -> None:
    key = events.bank_key(value_date.isoformat(), amount_paise, narration, ref)
    payment = Payment(id="PAY-" + hashlib.sha256(key.encode()).hexdigest()[:10], amount_paise=amount_paise,
                      value_date=value_date, narration=narration, payer_name=payer, source="bank",
                      utr=ref.strip().upper() or None)
    report.count(service.record_payment(conn, payment, key, now=now or _local(value_date)))


def ingest_buyer_report(conn, case_id: str, report_data: dict, report: Report, key: str | None = None) -> None:
    ts = datetime.fromisoformat(report_data["submitted"])
    value = {k: report_data[k] for k in ("amount_paise", "paid_on", "utr", "tds_paise", "invoice_numbers")
             if report_data.get(k) is not None}
    tds = f", TDS {fmt_inr(value['tds_paise'])} deducted" if value.get("tds_paise") else ""
    claim = f"Buyer reports paying {fmt_inr(value.get('amount_paise', 0))} on {value.get('paid_on')}{tds}"
    item = _ev(case_id, "buyer_page", f"buyer_page:{case_id}", ts, "payment_report", claim, value, U)
    report.count(service.record_input(conn, "buyer_submission", "buyer_page",
                                      key or events.buyer_key(f"{case_id}:{report_data['submitted']}"), case_id,
                                      [item], payload={"form": "payment"}, now=ts))


def ingest_signal(conn, provider: str, data: dict, report: Report) -> None:
    case_id = data["case"]
    ts = datetime.fromisoformat(data["fetched"])
    ref = data.get("url") or f"{provider}:{case_id}"
    tag = " (synthetic fixture)" if data.get("synthetic_fixture") else ""
    if provider == "crustdata":
        claim = (f"Public signal{tag}: headcount {data.get('headcount_change_pct')}%; {data.get('news', '')}").strip()
        items = [_ev(case_id, "crustdata", ref, ts, "distress_signal", claim,
                     {k: v for k, v in data.items() if k not in ("case", "customer")}, U, 0.5)]
    elif provider == "olostep":
        emails = data.get("emails") or []
        items = [_ev(case_id, "olostep", ref, ts, "public_contact",
                     f"Public contact page{tag} lists: {', '.join(emails) or 'no address'}", {"emails": emails}, U, 0.5)]
        customer = conn.execute("SELECT i.customer_id FROM cases c JOIN invoices i ON i.id = c.invoice_id "
                                "WHERE c.id = ?", (case_id,)).fetchone()
        for address in emails:
            _add_contact(conn, customer["customer_id"], address, "olostep", items[0].id)
    else:
        raise ValueError(f"unknown provider {provider}")
    report.count(service.record_input(conn, "evidence_changed", provider, f"{provider}:{case_id}:{data['fetched']}",
                                      case_id, items, now=ts))


def mark_history_processed(conn) -> int:
    """Backfill: what was already in the supplier's files when the agent starts does not wake the engine.

    The live inputs that follow do, and every run reads the whole history from the case file.
    """
    return conn.execute(
        "INSERT OR IGNORE INTO processed_events (event_id) SELECT id FROM events WHERE triggers_run = 1"
    ).rowcount


def queue_age_based_reminder(conn, case_id: str) -> None:
    """What a calendar-based tool had waiting in the outbox (demo case 2): the engine must block it."""
    contact = conn.execute(
        "SELECT ct.id FROM contacts ct JOIN invoices i ON i.customer_id = ct.customer_id JOIN cases c "
        "ON c.invoice_id = i.id WHERE c.id = ? AND ct.source = 'ledger'", (case_id,),
    ).fetchone()
    number = conn.execute("SELECT i.number FROM cases c JOIN invoices i ON i.id = c.invoice_id WHERE c.id = ?",
                          (case_id,)).fetchone()["number"]
    conn.execute(
        "INSERT INTO messages (id, case_id, contact_id, action, intent, subject, body, status) "
        "VALUES (?, ?, ?, 'PAYMENT_REMINDER', 'payment_reminder', ?, ?, 'queued')",
        (new_id("MSG"), case_id, contact["id"] if contact else "", f"Invoice {number}",
         f"A reminder about invoice {number}, which is now overdue."),
    )


def utc_now() -> datetime:
    return datetime.now(UTC)
