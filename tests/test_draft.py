from datetime import date

from dlra import draft, llm
from dlra.models import CaseBundle, Customer, Invoice
from dlra.policy import lint_leak, lint_tone

BUNDLE = CaseBundle(
    case_id="K-882", customer=Customer(id="N", canonical_name="Nilvarsha Polymers"),
    invoice=Invoice(id="INV-882", number="INV-882", customer_id="N", issue_date=date(2026, 10, 16),
                    due_date=date(2026, 11, 15), taxable_paise=35593200, gst_paise=6406800, gross_paise=42000000),
)


def test_no_model_means_the_template(policy):
    subject, body, facts = draft.draft("decline_condition_neutral", BUNDLE, {}, policy)
    assert "INV-882" in subject and "not able to accept the condition" in body
    assert not lint_tone(f"{subject}\n{body}") and not lint_leak(body, facts, policy.limits)


def test_every_template_passes_the_lints(policy):
    for path in draft.TEMPLATES.glob("*.md"):
        intent = path.stem
        if intent == "buyer_intro":
            continue
        subject, body, facts = draft.draft(f"{intent}:2026-12-15" if intent == "reminder_near_due" else intent,
                                           BUNDLE, {"installments_paise": [21000000, 21000000]}, policy)
        assert not lint_tone(f"{subject}\n{body}"), intent
        assert not lint_leak(f"{subject}\n{body}", facts, policy.limits), intent
        assert "{{" not in body and "{{" not in subject, intent


def test_a_threatening_model_draft_is_retried_then_replaced(policy):
    asked = []

    def model(prompt_id, prompt, schema):
        asked.append(prompt)
        return {"subject": "INV-882 FINAL WARNING", "body": "Pay INV-882 or face legal action!"}

    with llm.use(model):
        subject, body, _ = draft.draft("neutral_question", BUNDLE, {}, policy)
    assert len(asked) == 2 and "rejected" in asked[1]
    assert "legal" not in body and "warning" not in subject.lower()


def test_a_draft_that_leaks_a_limit_falls_back(policy):
    leak = {"subject": "INV-882 plan", "body": "For INV-882 we can allow up to 3 instalments over 60 days."}
    with llm.use(lambda *_: leak):
        _, body, _ = draft.draft("confirmation_request_exact_dates", BUNDLE, {"installments_paise": [1, 2]}, policy)
    assert "60 days" not in body and "3 instalments" not in body


def test_payment_terms_in_the_facts_are_not_a_leak(policy):
    facts = "invoice: INV-882\nterms: Net 60 days"
    assert lint_leak("Your terms are Net 60 days.", facts, policy.limits) == []


def test_the_drafter_never_sees_limits(policy):
    seen = []
    with llm.use(lambda pid, prompt, schema: seen.append(prompt) or {"subject": "INV-882", "body": "INV-882 ok"}):
        draft.draft("confirmation_request_exact_dates", BUNDLE, {"installments_paise": [21000000, 21000000]}, policy)
    for limit in ("60 days", "25%", "max_instalments", "late_fee_waiver"):
        assert limit not in seen[0]
