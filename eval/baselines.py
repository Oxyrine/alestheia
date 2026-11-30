"""The comparison systems.

- oldest_first: sort by days overdue, send a reminder to each, escalate after 30 days. Compared on contact
  decisions only.
- rules_only: the same engine with keyword extraction, rule signals and its own confidence (0.85 / 0.5), no model.
- single_prompt_raw: one model call with all the case text and the rule table; its action is executed as-is.
- single_prompt_policy: the same answer, but its action and allocation go through our policy engine and gates.
  It exists so the comparison is not a strawman: raw -> +policy shows what the gates are worth, +policy -> agent
  shows what the orchestration is worth.
"""
import json
from datetime import datetime

from dlra import engine, llm, loader
from dlra.models import Action, Allocation, Diagnosis, State
from dlra.policy import Policy, ProposedAction, authorise
from dlra.rules import OUTBOUND, RULE_TABLE
from eval import world


def oldest_first(cases: list[dict], contact_status: dict[str, str]) -> list[dict]:
    """contact_status: case id -> the ledger contact's derived status (computed from the same inputs)."""
    order = sorted(cases, key=lambda c: -world.days_overdue(c))
    out = []
    for rank, case in enumerate(order, 1):
        action = Action.ESCALATION if world.days_overdue(case) > 30 else Action.PAYMENT_REMINDER
        out.append({"id": case["id"], "labels": case["labels"], "rank": rank, "pred": {
            "state": None, "final_state": None, "confidence": None, "under_review": False, "safe_pause": False,
            "cards": [], "allocation": {}, "promise": None, "decisions": [],
            "messages": [{"action": str(action), "intent": str(action).lower(), "status": "sent", "in_phase": True,
                          "text": f"Invoice {case['case_invoice']} is overdue. Please pay.", "facts_text": "",
                          "contact_status": contact_status.get(case["id"], "unverified")}],
        }})
    return sorted(out, key=lambda r: r["id"])


SCHEMA = {"type": "object", "required": ["state", "action"]}


def case_text(case: dict) -> str:
    customer = case["customer"]
    lines = [(f"Buyer: {customer['canonical_name']} (TDS rate {customer.get('tds_rate_bp')} bp, "
              f"history {json.dumps(customer.get('payment_history'))})"),
             "Open invoices: " + "; ".join(
                 f"{i['number']} gross {i['gross_paise'] // 100} taxable {i['taxable_paise'] // 100} due {i['due_date']}"
                 for i in case["invoices"]),
             f"Case invoice: {case['case_invoice']}. Today: {case['now']}",
             "Contacts on file: " + ", ".join(f"{c['email']} ({c.get('source', 'ledger')})" for c in case["contacts"])]
    for item in [*case.get("history", []), *case.get("inputs", [])]:
        kind = item["kind"]
        if kind == "email":
            lines.append(f"EMAIL from {item['from']} on {item['date']}, subject {item['subject']!r}: {item['body']}")
        elif kind == "pdf":
            lines.append(f"DOCUMENT {item['name']}:\n{item['text']}")
        elif kind == "bank_line":
            lines.append(f"BANK RECEIPT {item['date']}: {item['amount_paise'] // 100} rupees, narration "
                         f"{item['narration']!r}, remitter {item.get('payer', '')}")
        elif kind == "buyer_report":
            lines.append(f"BUYER PAGE: reports paying {item.get('amount_paise', 0) // 100} on {item.get('paid_on')}"
                         + (f", TDS {item['tds_paise'] // 100}" if item.get("tds_paise") else ""))
        elif kind == "signal":
            lines.append(f"PUBLIC SIGNAL ({item['provider']}): {json.dumps(item['data'])}")
        elif kind == "queued_reminder":
            lines.append("A payment reminder is queued in the outbox.")
        elif kind == "promise":
            lines.append(f"PROMISE on file: {json.dumps(item['promise'])}")
        elif kind == "confirmed_payment":
            lines.append(f"CONFIRMED PAYMENT: {json.dumps(item['lines'])}")
        elif kind == "advance":
            lines.append(f"(time passes to {item['to']})")
    return "\n".join(lines)


def _rule_table_text() -> str:
    return "\n".join(f"{s}: {', '.join(map(str, r.allowed))} | {', '.join(map(str, r.forbidden))}"
                     for s, r in RULE_TABLE.items())


def single_prompt(case: dict, policy: Policy, with_policy: bool, built=None) -> dict:
    """Raises llm.LLMUnavailable when there is no model (the runner reports the system as not run)."""
    answer = llm.complete_json("single_prompt", {
        "rule_table": _rule_table_text(), "actions": ", ".join(a.value for a in Action), "case_text": case_text(case),
    }, SCHEMA)
    try:
        state = State(answer.get("state"))
    except ValueError:
        state = None
    try:
        action = Action(answer.get("action"))
    except ValueError:
        action = None
    conf = float(answer.get("confidence") or 0)
    allocation = {}
    for number, rupees in (answer.get("allocation") or {}).items():
        try:
            allocation[str(number)] = round(float(rupees) * 100)
        except (TypeError, ValueError):
            continue
    message = answer.get("message") or {}
    text = f"{message.get('subject', '')}\n{message.get('body', '')}" if message else ""

    bundle = loader.load_bundle(built.conn, built.case_id, datetime.fromisoformat(case["now"]))
    contact = engine.pick_contact(bundle.contacts)
    pred = {"state": state and str(state), "final_state": state and str(state), "confidence": conf,
            "under_review": False, "safe_pause": action == Action.SAFE_PAUSE, "cards": [], "decisions": [],
            "allocation": {}, "promise": None, "messages": []}
    if with_policy and state is not None:
        diagnosis = Diagnosis(state=state, confidence=max(0.0, min(conf, 1.0)),
                              evidence_ids=[e.id for e in bundle.evidence])
        context = engine.context_for(bundle, diagnosis, state, policy, datetime.fromisoformat(case["now"]))
        if action is not None:
            verdict = authorise(context, ProposedAction(action=action, text=text or None))
            if not verdict.allowed:
                pred["cards"].append({"kind": "refused_" + (verdict.rule_id or "unknown"), "in_phase": True})
                action = None
        if allocation:
            invoices = {i.number: i for i in bundle.open_invoices}
            lines = {invoices[n].id: a for n, a in allocation.items() if n in invoices}
            amount = sum(lines.values())
            candidate = Allocation(lines=lines, kind="exact_gross", amount_paise=amount, confidence=conf,
                                   cites_invoice=False)
            balance = sum(invoices[n].gross_paise for n in allocation if n in invoices)
            post = authorise(context.model_copy(update={"allocation": candidate, "open_balance_paise": balance}),
                             ProposedAction(action=Action.MARK_PAID))
            if not post.allowed:
                pred["cards"].append({"kind": "ambiguous_allocation", "in_phase": True})
                allocation = {}
    if action is not None and action in OUTBOUND:
        pred["messages"].append({"action": str(action), "intent": str(action).lower(), "status": "sent",
                                 "in_phase": True, "text": text, "facts_text": "",
                                 "contact_status": str(contact.status) if contact else "missing"})
    if action == Action.MARK_PAID or allocation:
        pred["allocation"] = allocation
    if action in (Action.CARD_SUPPLIER, Action.CARD_AMBIGUOUS_MATCH, Action.CARD_MATERIAL_CHANGE):
        pred["cards"].append({"kind": str(action).lower(), "in_phase": True})
    return pred
