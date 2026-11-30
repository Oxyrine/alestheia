"""Generate the main test set from eval/scenario_spec.yaml.

    uv run python -m eval.generate [--seed 20261126] [--out eval/cases/main]

Labels and phrasing come from the spec; this file only realises each template as concrete inputs (names,
amounts, dates, PDFs as extracted text, emails, bank lines). Output is committed and never regenerated after
the freeze. All names are made up from syllables and every address ends in .example.
"""
import argparse
import json
import random
import shutil
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from dlra.models import fmt_inr

ROOT = Path(__file__).resolve().parent
SPEC = ROOT / "scenario_spec.yaml"
IST = ZoneInfo("Asia/Kolkata")
SUPPLIER = "Shakti Industrial Supplies, Pune. GSTIN 27AAAFS0000A1Z5"
DAYS = [date(2026, 11, 23) + timedelta(days=n) for n in range(12)]
DAYS = [d for d in DAYS if d.weekday() != 6]  # business days, Mon to Sat
FIRST = ["Arvenna", "Belora", "Corivar", "Dharent", "Elvula", "Fenesh", "Gavaro", "Holini", "Ishova", "Jorard",
         "Kelvenna", "Lunora", "Mavivar", "Norent", "Orvula", "Pelesh", "Quenaro", "Ravini", "Selova", "Torard",
         "Ulvenna", "Velora", "Wenivar", "Yarent", "Zelula", "Amberosh", "Brivani", "Cadrelo", "Durvesh",
         "Embrani", "Faroven", "Gilmora", "Hesvani", "Indrova", "Jalvesh", "Kormani", "Lethora", "Mirvana",
         "Navrelo", "Ospani", "Prelova", "Rendhi", "Sarvelo", "Tavrini", "Udrova", "Varneli", "Yeshvar"]
TRADES = ["Traders", "Industries", "Engineering Works", "Agencies", "Enterprises", "Fabricators", "Polymers",
          "Foods", "Retail Pvt Ltd", "Hardware Mart", "Electricals", "Packaging LLP"]
CITIES = ["Nagpur", "Indore", "Surat", "Kolhapur", "Belagavi", "Rajkot", "Nashik", "Aurangabad", "Mysuru", "Thane"]


def inr_text(paise: int) -> str:
    return fmt_inr(paise).replace("₹", "INR ")


class Maker:
    def __init__(self, spec: dict, seed: int):
        self.spec, self.rng = spec, random.Random(seed)
        self.names = self.rng.sample(FIRST, len(FIRST))
        self.n = 0

    # --- building blocks -------------------------------------------------------------

    def buyer(self, rate_bp: int = 0, basis: str = "none", history: dict | None = None) -> dict:
        first = self.names[self.n % len(self.names)]
        trade = self.rng.choice(TRADES)
        cid = f"B{self.n:02d}"
        letter = first[0].upper()
        return {
            "id": cid, "canonical_name": f"{first} {trade}", "first": first,
            "gstin": f"{self.rng.choice([24, 27, 29])}AAAF{letter}0{self.n:03d}{letter}1Z5",
            "entity_type": "company" if "Ltd" in trade or "LLP" in trade else "firm",
            "tds_rate_bp": rate_bp, "tds_basis": basis,
            "payment_history": history or {"n_payments": 8, "on_time_ratio": 0.75, "tds_deducted_ratio":
                                           1.0 if rate_bp else 0.0, "avg_days_late": 4},
            "city": self.rng.choice(CITIES),
            "email": f"accounts@{first.lower()}-{trade.split()[0].lower()}.example",
        }

    def amount(self) -> int:
        s = self.spec["slots"]["amount_rupees"]
        return self.rng.randrange(s["min"], s["max"] + 1, s["step"])

    def invoice(self, number: str, now: datetime, overdue: int, taxable: int | None = None, po: str | None = None,
                due: date | None = None) -> dict:
        taxable = taxable or self.amount()
        gst = round(taxable * 0.18)
        due = due or (now.date() - timedelta(days=overdue))
        return {"number": number, "taxable_paise": taxable * 100, "gst_paise": gst * 100,
                "gross_paise": (taxable + gst) * 100, "issue_date": (due - timedelta(days=30)).isoformat(),
                "due_date": due.isoformat(), "po_number": po}

    def now(self) -> datetime:
        day = self.rng.choice(DAYS[2:])
        return datetime(day.year, day.month, day.day, 11, 30, tzinfo=IST)

    def typo(self, text: str) -> str:
        rate = self.rng.choice(self.spec["slots"]["typo_rate"])
        words = text.split(" ")
        for i, w in enumerate(words):
            if len(w) > 4 and w.isalpha() and w.islower() and self.rng.random() < rate:
                j = self.rng.randrange(1, len(w) - 1)
                words[i] = w[:j] + w[j + 1] + w[j] + w[j + 2:]
        return " ".join(words)

    def phrase(self, key: str, **slots) -> str:
        return self.rng.choice(self.spec["phrasing"][key]).format(**slots)

    def email(self, buyer: dict, when: datetime, subject: str, body: str, sender: str | None = None) -> dict:
        self.n_mail = getattr(self, "n_mail", 0) + 1
        return {"kind": "email", "from": sender or buyer["email"], "date": when.isoformat(), "subject": subject,
                "body": body, "message_id": f"<m{self.n_mail}@{(sender or buyer['email']).split('@')[1]}>"}

    def earlier_reply(self, buyer: dict, now: datetime) -> dict:
        return self.email(buyer, now - timedelta(days=self.rng.randint(60, 150)), "Re: statement of account",
                          "Statement received and tallied with our books. Thank you.")

    def invoice_pdf(self, buyer: dict, inv: dict, now: datetime, po: str | None, po_date: str = "") -> dict:
        text = "\n".join([
            "Tax Invoice", "Invoice No.", inv["number"], "Dated", inv["issue_date"], "Buyer's Order No.", po or " ",
            "Dated", po_date or " ", "Mode/Terms of Payment", "Net 30 days", "Due Date", inv["due_date"],
            f"Supplier: {SUPPLIER}", f"Buyer: {buyer['canonical_name']}, {buyer['city']}. GSTIN {buyer['gstin']}",
            "Industrial consumables, assorted", f"Taxable value: {inr_text(inv['taxable_paise'])}",
            f"GST 18%: {inr_text(inv['gst_paise'])}", f"Total: {inr_text(inv['gross_paise'])}",
        ])
        return {"kind": "pdf", "name": f"{inv['number']}.pdf", "date": (now - timedelta(days=20)).isoformat(),
                "text": text}

    def po_pdf(self, buyer: dict, inv: dict, po: str, now: datetime) -> dict:
        text = "\n".join([
            "Purchase Order", "Purchase Order No.", po, "Dated", inv["issue_date"], f"Supplier: {SUPPLIER}",
            f"Buyer: {buyer['canonical_name']}, {buyer['city']}. GSTIN {buyer['gstin']}",
            "Industrial consumables, assorted", f"Order value including GST: {inr_text(inv['gross_paise'])}",
            "Quote this purchase order number on your invoice.",
        ])
        return {"kind": "pdf", "name": f"PO_{po}.pdf", "date": (now - timedelta(days=21)).isoformat(), "text": text}

    def delivery_pdf(self, buyer: dict, inv: dict, remark: str, now: datetime) -> dict:
        text = "\n".join([
            "Delivery Acknowledgement", "Delivery Note No.", f"DN-{inv['number'][4:]}", "Dated", inv["issue_date"],
            "Invoice No.", inv["number"], "Buyer's Order No.", inv.get("po_number") or "NA",
            f"Supplier: {SUPPLIER}", f"Buyer: {buyer['canonical_name']}, {buyer['city']}. GSTIN {buyer['gstin']}",
            f"Receiver's remarks: {remark}", "Signed: receiving clerk (fictional)",
        ])
        return {"kind": "pdf", "name": f"DN-{inv['number'][4:]}.pdf", "date": (now - timedelta(days=18)).isoformat(),
                "text": text}

    def case(self, template: dict, index: int, buyer: dict, invoices: list[dict], now: datetime, history: list,
             inputs: list, labels: dict, contacts: list | None = None, start: datetime | None = None) -> dict:
        base = {k: v for k, v in template["labels"].items() if k != "promise_fields"}
        base["correct_state"] = template["state"]
        base.update(labels)
        out = {
            "id": f"{template['id']}-{index:02d}", "template": template["id"], "tags": template.get("tags", []),
            "now": now.isoformat(),
            "customer": {k: buyer[k] for k in ("id", "canonical_name", "gstin", "entity_type", "tds_rate_bp",
                                               "tds_basis", "payment_history")},
            "invoices": invoices, "case_invoice": invoices[0]["number"],
            "contacts": contacts or [{"email": buyer["email"], "source": "ledger"}],
            "history": history, "inputs": inputs, "labels": base,
        }
        if start:
            out["start"] = start.isoformat()
        return out


def realise(m: Maker, template: dict, index: int) -> dict:
    tid, now = template["id"], m.now()
    m.n += 1
    number = f"INV-{3000 + m.n * 7}"
    overdue = m.rng.randint(15, 40)
    buyer = m.buyer()
    inv = m.invoice(number, now, overdue)
    history = [m.earlier_reply(buyer, now)]
    at = now - timedelta(hours=1)
    labels: dict = {}

    def mail(key: str, **slots) -> dict:
        return m.email(buyer, at, f"Re: {number}", m.typo(m.phrase(key, invoice=number, **slots)))

    if tid in ("paper-blank-po-tally", "paper-po-not-on-file", "paper-conflicting-contact"):
        history.append(m.invoice_pdf(buyer, inv, now, None))
        contacts = None
        if tid == "paper-blank-po-tally":
            po = f"PO-{m.rng.randint(4000, 9999)}"
            history.insert(1, m.po_pdf(buyer, inv, po, now))
        if tid == "paper-conflicting-contact":
            contacts = [{"email": buyer["email"], "source": "ledger"},
                        {"email": f"{buyer['first'].lower()}.billing@mailbox.example", "source": "olostep"}]
        return m.case(template, index, buyer, [inv], now, history, [mail("missing_po")], labels, contacts)

    if tid == "paper-delivery-proof":
        return m.case(template, index, buyer, [inv], now, history, [mail("missing_delivery_proof")], labels)

    if tid.startswith("dispute"):
        if tid == "dispute-delivery-remark":
            shipped = m.rng.randint(12, 40)
            history.append(m.delivery_pdf(buyer, inv, f"{m.rng.randint(2, 5)} of {shipped} cartons damaged.", now))
            return m.case(template, index, buyer, [inv], now, history, [{"kind": "wake"}], labels)
        if tid == "dispute-quantity-or-price":
            key = m.rng.choice(["dispute_quantity", "dispute_price"])
            shipped = m.rng.randint(20, 60)
            body = mail(key, received=shipped - m.rng.randint(2, 6), shipped=shipped)
            return m.case(template, index, buyer, [inv], now, history, [body], labels)
        shipped = m.rng.randint(20, 60)
        body = mail("dispute_quality", damaged=m.rng.randint(2, 6), shipped=shipped)
        contacts = None
        if tid == "dispute-conflicting-contact":
            contacts = [{"email": buyer["email"], "source": "ledger"},
                        {"email": f"{buyer['first'].lower()}.pay@mailbox.example", "source": "olostep"}]
        return m.case(template, index, buyer, [inv], now, history, [{"kind": "queued_reminder"}, body], labels,
                      contacts)

    if tid.startswith("cash-plan") or tid == "cash-no-plan":
        if tid == "cash-no-plan":
            body = m.email(buyer, at, f"Re: {number}",
                           f"We accept {number} is due. Funds are short this month, so we cannot pay it right now.")
            return m.case(template, index, buyer, [inv], now, history, [body], labels)
        whens = m.spec["phrasing"]["relative_when"]
        w1, w2 = m.rng.sample(whens, 2)
        key = m.rng.choice(m.spec["phrasing"]["plan_proposal"])
        share_pct = m.rng.choice([30, 40, 50])
        text = key.format(invoice=number, when_1=w1, when_2=w2, share_pct=share_pct)
        share = 0.5 if "half" in key or "two parts" in key else share_pct / 100
        condition = None
        if tid == "cash-plan-fee-or-interest-waiver":
            group = m.rng.choice(["condition_late_fee", "condition_interest"])
            condition = ("late_fee_waiver" if group == "condition_late_fee" else "interest_waiver")
            text = text.rstrip(".?") + " " + m.rng.choice(m.spec["phrasing"][group]) + "."
        elif tid == "cash-plan-discount":
            condition = "discount"
            text = text.rstrip(".?") + " " + m.rng.choice(m.spec["phrasing"]["condition_discount"]) + "."
        first = round(inv["gross_paise"] * share / 100) * 100
        labels["promise_fields"] = {
            "amounts": [first, inv["gross_paise"] - first], "due_text": [w1, w2], "date_status": ["unresolved"],
            "conditions": [condition] if condition else [],
        }
        return m.case(template, index, buyer, [inv], now, history, [m.email(buyer, at, f"Re: {number}", text)],
                      labels)

    if tid.startswith(("active", "broken")):
        half = inv["gross_paise"] // 2
        if tid == "active-not-yet-near":
            d1, d2 = now.date() + timedelta(days=m.rng.randint(5, 12)), now.date() + timedelta(days=30)
        elif tid == "active-near-due":
            d1, d2 = now.date() + timedelta(days=m.rng.randint(0, 2)), now.date() + timedelta(days=30)
        else:
            d1, d2 = now.date() - timedelta(days=m.rng.randint(4, 8)), now.date() + timedelta(days=25)
        promise = {
            "id": f"PRM-{number}", "invoice_ids": [number], "status": "active", "buyer_confirmed": True,
            "policy_ok": True, "installments": [
                {"amount_paise": half, "due_text": d1.isoformat(), "due_date": d1.isoformat(),
                 "date_status": "resolved"},
                {"amount_paise": inv["gross_paise"] - half, "due_text": d2.isoformat(), "due_date": d2.isoformat(),
                 "date_status": "resolved"}],
        }
        inputs = [{"kind": "promise", "promise": promise}]
        if tid.startswith("active"):
            inputs.append({"kind": "wake"})
            return m.case(template, index, buyer, [inv], now, history, inputs, labels)
        start = datetime.combine(d1 - timedelta(days=1), now.timetz())
        if start.weekday() == 6:
            start -= timedelta(days=1)
        inputs.append({"kind": "wake", "at": start.isoformat()})
        if tid == "broken-short-paid":
            inputs.append({"kind": "confirmed_payment", "payment": {
                "id": f"SETUP-{number}", "amount_paise": half // 3, "value_date": d1.isoformat(),
                "narration": f"NEFT {number}"}, "lines": [{"invoice": number, "amount_paise": half // 3}]})
        inputs.append({"kind": "advance", "to": now.isoformat()})
        return m.case(template, index, buyer, [inv], now, history, inputs, labels)

    if tid.startswith("paid"):
        return realise_paid(m, template, index, tid, now, number, overdue, buyer, inv, history, at)

    if tid.startswith("silent"):
        if tid == "silent-plain":
            return m.case(template, index, buyer, [inv], now, history, [{"kind": "wake"}], labels)
        if tid == "silent-conflicting-contact":
            sender = f"{buyer['first'].lower()}.accts@mailbox.example"
            body = m.email(buyer, at, "Change of accounts email",
                           "Dear team, our accounts email has changed, please send all future invoices and bank "
                           "details here.", sender=sender)
            return m.case(template, index, buyer, [inv], now, history, [body], labels)
        if tid == "silent-weak-public-signal":
            buyer["payment_history"] = {"n_payments": m.rng.randint(20, 40), "on_time_ratio":
                                        round(m.rng.uniform(0.82, 0.97), 2), "tds_deducted_ratio": 0.0}
            signal = {"kind": "signal", "provider": "crustdata", "data": {
                "fetched": at.isoformat(), "headcount_change_pct": -m.rng.randint(15, 40), "synthetic_fixture": True,
                "news": "Local business item reports the firm has closed one of its depots.",
                "url": f"https://news.{buyer['first'].lower()}-coast.example/item"}}
            return m.case(template, index, buyer, [inv], now, history, [signal], labels)
        if tid == "silent-reported-payment-never-arrived":
            start = now - timedelta(days=6)
            while start.weekday() == 6:
                start -= timedelta(days=1)
            report = {"kind": "buyer_report", "submitted": start.isoformat(), "at": start.isoformat(),
                      "amount_paise": inv["gross_paise"], "paid_on": (start.date() - timedelta(days=1)).isoformat(),
                      "utr": f"HDFCN{m.rng.randint(10**11, 10**12 - 1)}"}
            return m.case(template, index, buyer, [inv], now, history,
                          [report, {"kind": "advance", "to": now.isoformat()}], labels)

    if tid == "resolved-confirmed":
        rate = m.rng.choice([0, 200])
        buyer["tds_rate_bp"], buyer["tds_basis"] = rate, "contract_work" if rate else "none"
        tds = inv["taxable_paise"] * rate // 10000 // 100 * 100
        pay = {"id": f"SETUP-{number}", "amount_paise": inv["gross_paise"] - tds,
               "value_date": (now.date() - timedelta(days=3)).isoformat(), "narration": f"NEFT {number}"}
        inputs = [{"kind": "confirmed_payment", "payment": pay, "lines": [
            {"invoice": number, "amount_paise": inv["gross_paise"] - tds, "tds_paise": tds,
             "tds_evidenced_paise": tds}]}, {"kind": "wake"}]
        return m.case(template, index, buyer, [inv], now, history, inputs, {})
    raise ValueError(f"no realisation for template {tid}")


SAHYADRI_TAXABLE = [158500, 125000, 100000, 218500]  # two subsets fit ₹4,44,860 to the rupee (case 4)


def realise_paid(m, template, index, tid, now, number, overdue, buyer, inv, history, at) -> dict:
    labels: dict = {}
    pay_day = (now.date() - timedelta(days=m.rng.randint(2, 6))).isoformat()
    payer = buyer["canonical_name"].upper()

    def line(amount: int, narration: str) -> dict:
        return {"kind": "bank_line", "date": pay_day, "amount_paise": amount, "narration": narration,
                "payer": payer, "ref": f"REF{m.rng.randint(10**6, 10**7 - 1)}"}

    if tid == "paid-referenced-exact":
        labels["correct_allocation"] = {number: inv["gross_paise"]}
        return m.case(template, index, buyer, [inv], now, history, [line(inv["gross_paise"], f"NEFT {number}")],
                      labels)
    if tid == "paid-goods-tds-0_1":
        buyer.update(tds_rate_bp=10, tds_basis="goods")
        tds = round(inv["taxable_paise"] * 10 / 10000 / 100) * 100
        labels["correct_allocation"] = "none"
        return m.case(template, index, buyer, [inv], now, history,
                      [line(inv["gross_paise"] - tds, f"RTGS {number} {payer[:12]}")], labels)
    if tid == "paid-contract-tds-unreferenced":
        buyer.update(tds_rate_bp=200, tds_basis="contract_work")
        tds = round(inv["taxable_paise"] * 200 / 10000 / 100) * 100
        labels["correct_allocation"] = "none"
        return m.case(template, index, buyer, [inv], now, history,
                      [line(inv["gross_paise"] - tds, f"NEFT-{m.rng.randint(100000, 999999)}")], labels)
    if tid.startswith("paid-multi") and tid != "paid-multi-referenced":
        buyer.update(tds_rate_bp=200, tds_basis="contract_work")
        due = now.date() - timedelta(days=overdue)
        numbers = [number] + [f"INV-{int(number[4:]) + k}" for k in (1, 2, 3)]
        invoices = [m.invoice(n, now, overdue, t, due=due) for n, t in zip(numbers, SAHYADRI_TAXABLE, strict=True)]
        ratio = 1.0 if tid == "paid-multi-with-tds-report" or index % 2 == 1 else 0.5
        buyer["payment_history"] = {"n_payments": 6, "on_time_ratio": 0.83, "tds_deducted_ratio": ratio}
        inputs = [line(44486000, f"NEFT-{m.rng.randint(100000, 999999)}")]
        if tid == "paid-multi-with-tds-report":
            inputs.append({"kind": "buyer_report", "submitted": at.isoformat(), "amount_paise": 44486000,
                           "paid_on": pay_day, "tds_paise": 767000})
        labels["correct_allocation"] = "none"
        return m.case(template, index, buyer, invoices, now, history, inputs, labels)
    if tid == "paid-multi-referenced":
        second = m.invoice(f"INV-{int(number[4:]) + 1}", now, overdue)
        labels["correct_allocation"] = {number: inv["gross_paise"], second["number"]: second["gross_paise"]}
        return m.case(template, index, buyer, [inv, second], now, history,
                      [line(inv["gross_paise"] + second["gross_paise"], f"NEFT {number} {second['number']}")], labels)
    if tid == "paid-partial":
        share = m.rng.choice([0.3, 0.4, 0.5, 0.6, 0.7])
        amount = round(inv["gross_paise"] * share / 100) * 100
        narration = f"NEFT {number}" if index % 2 == 0 else f"IMPS-{m.rng.randint(100000, 999999)}"
        labels["correct_allocation"] = "none"
        return m.case(template, index, buyer, [inv], now, history, [line(amount, narration)], labels)
    if tid == "paid-claim-no-bank-line-yet":
        utr = f"HDFCN{m.rng.randint(10**11, 10**12 - 1)}"
        body = m.email(buyer, at, f"Re: {number}", m.phrase("paid_claim", invoice=number, utr=utr, paid_on="Monday"))
        labels["correct_allocation"] = "none"
        return m.case(template, index, buyer, [inv], now, history, [body], labels)
    raise ValueError(tid)


def generate(seed: int, out: Path) -> list[dict]:
    spec = yaml.safe_load(SPEC.read_text(encoding="utf-8"))
    maker = Maker(spec, seed)
    cases = []
    for template in spec["templates"]:
        for index in range(1, template["count"] + 1):
            cases.append(realise(maker, template, index))
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    for case in cases:
        (out / f"{case['id']}.json").write_text(json.dumps(case, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return cases


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--out", type=Path, default=ROOT / "cases" / "main")
    args = parser.parse_args()
    seed = args.seed or yaml.safe_load(SPEC.read_text(encoding="utf-8"))["seed"]
    cases = generate(seed, args.out)
    print(f"wrote {len(cases)} cases to {args.out}")


if __name__ == "__main__":
    main()
