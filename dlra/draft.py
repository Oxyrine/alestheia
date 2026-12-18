"""Drafting outbound messages. Code picks the intent and the facts; the model only words them.

`make_drafter(policy)` returns the engine's Drafter: (intent, bundle, facts) -> (subject, body, facts_text).
Every model draft is linted (tone, leaked limits, length, invoice number present). A failing draft is
regenerated once, then replaced by the hand-written template for that intent. Outbound never depends on
the model being up, and the policy engine lints the final text again before anything is queued.
"""
import re
from collections.abc import Callable
from pathlib import Path

import yaml

from dlra import llm
from dlra.models import CaseBundle, fmt_inr
from dlra.policy import Policy, lint_leak, lint_tone

TEMPLATES = Path(__file__).resolve().parent / "prompts" / "templates"
SUPPLIER_FILE = Path(__file__).resolve().parent.parent / "config" / "supplier.yaml"
MAX_BODY = 1200
PURPOSES = {
    "request_missing_item": "Ask which single document or detail is missing so the buyer can process the invoice.",
    "dispute_ack_request_evidence": "Acknowledge the buyer's complaint, say reminders are stopped, and ask for "
                                    "photos or details of the problem.",
    "decline_condition_neutral": "Say politely that the condition attached to the proposal cannot be accepted on "
                                 "this invoice. Do not explain why and do not mention any limit.",
    "confirmation_request_exact_dates": "Thank the buyer for the proposed plan and ask for the exact calendar date "
                                        "of each payment.",
    "reminder_near_due": "Gently note that a payment the buyer confirmed is due soon.",
    "ask_bank_reference": "Thank the buyer for letting us know about the payment and ask for the bank reference "
                          "(UTR), the invoices it covers and any TDS certificate. The payment is not confirmed yet: "
                          "do not thank them for it or say it was received.",
    "ask_bank_reference_after_expiry": "Say the payment the buyer mentioned has not been found and ask for the UTR "
                                       "or payment advice.",
    "neutral_question": "Ask, without any pressure, whether the invoice reached them and whether anything is needed.",
    "payment_reminder": "Ask when the invoice will be paid.",
}
DRAFT_SCHEMA = {"type": "object", "required": ["subject", "body"]}


def supplier() -> dict:
    return yaml.safe_load(SUPPLIER_FILE.read_text(encoding="utf-8"))


def base_intent(intent: str) -> str:
    return intent.split(":", 1)[0]


def facts_for(intent: str, bundle: CaseBundle, extra: dict) -> dict[str, str]:
    """The only facts the drafter ever sees. Supplier limits are never among them."""
    invoice = bundle.invoice
    facts = {
        "invoice": invoice.number,
        "buyer": bundle.customer.canonical_name,
        "supplier": supplier()["name"],
        "amount": fmt_inr(invoice.gross_paise - invoice.credit_note_paise),
        "invoice_due_date": invoice.due_date.isoformat(),
    }
    if ":" in intent:
        facts["due_date"] = intent.split(":", 1)[1]
    if "installments_paise" in extra:
        facts["installments"] = " and ".join(fmt_inr(a) for a in extra["installments_paise"])
    if extra.get("amounts_inferred"):
        facts["amounts_note"] = " We have assumed equal amounts for now, so please confirm the amount of each part too."
    if "amount" in extra:
        facts["payment_amount"] = f" of {extra['amount']}"
    if "item" in extra:
        facts["item"] = extra["item"]
    return facts


def facts_text(facts: dict[str, str]) -> str:
    return "\n".join(f"{k}: {v}" for k, v in facts.items())


def template(intent: str, facts: dict[str, str]) -> tuple[str, str]:
    path = TEMPLATES / f"{base_intent(intent)}.md"
    if not path.exists():
        path = TEMPLATES / "neutral_question.md"
    values = {"item": "for example the PO number or a delivery document", "installments": "in parts",
              "payment_amount": "", "due_date": "the agreed date", **facts}
    text = re.sub(r"\{\{(\w+)\}\}", lambda m: values.get(m.group(1), ""), path.read_text(encoding="utf-8"))
    head, _, body = text.partition("\n\n")
    return head.removeprefix("Subject:").strip(), body.strip()


_ASSERTS_PAYMENT = re.compile(
    r"\b(thank(s| you) for (the|your) (payment|remittance)|payment (has been |was )?received|received (the|your) payment)\b",
    re.IGNORECASE,
)


def problems(subject: str, body: str, facts: dict[str, str], policy: Policy) -> list[str]:
    text = f"{subject}\n{body}"
    out = [f"tone: {h}" for h in lint_tone(text, facts_text(facts))]
    out += [f"reveals a limit: {h}" for h in lint_leak(text, facts_text(facts), policy.limits)]
    if len(body) > MAX_BODY:
        out.append("too long")
    if facts["invoice"] not in text:
        out.append("does not name the invoice")
    if _ASSERTS_PAYMENT.search(text):  # nothing is drafted after a payment is confirmed, so it never is when we write
        out.append("says a payment was received, which is not confirmed")
    if re.search(r"https?://", text):
        out.append("contains a link the code did not supply")
    return out


def draft(intent: str, bundle: CaseBundle, extra: dict, policy: Policy, use_llm: bool = True) -> tuple[str, str, str]:
    facts = facts_for(intent, bundle, extra)
    retry_note = ""
    for _ in range(2 if use_llm else 0):
        try:
            answer = llm.complete_json("draft", {
                "intent": base_intent(intent), "purpose": PURPOSES.get(base_intent(intent), "A short neutral note."),
                "facts": facts_text(facts), "supplier": facts["supplier"], "retry_note": retry_note,
            }, DRAFT_SCHEMA)
        except llm.LLMUnavailable:
            break
        subject, body = str(answer.get("subject", "")).strip(), str(answer.get("body", "")).strip()
        found = problems(subject, body, facts, policy) if subject and body else ["empty draft"]
        if not found:
            return subject, body, facts_text(facts)
        retry_note = f"Your previous draft was rejected ({'; '.join(found)}). Fix that."
    subject, body = template(intent, facts)
    return subject, body, facts_text(facts)


def make_drafter(policy: Policy, use_llm: bool = True) -> Callable[[str, CaseBundle, dict], tuple[str, str, str]]:
    def run(intent: str, bundle: CaseBundle, extra: dict) -> tuple[str, str, str]:
        return draft(intent, bundle, extra, policy, use_llm)

    return run
