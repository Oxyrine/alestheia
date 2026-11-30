"""A stand-in model for tests: deterministic answers per prompt, never a network call.

It is a test double, not a cache: nothing it answers is written to cache/llm/.
"""
import json
import re

from dlra import extract

DEMO_STATES = {"INV-1041": "PAPERWORK", "INV-1052": "DISPUTE", "INV-882": "CASH_CONSTRAINT",
               "INV-1060": "PAID_UNMATCHED", "INV-1077": "SILENT_UNKNOWN", "INV-1089": "SILENT_UNKNOWN"}


def _between(prompt: str, start: str, end: str) -> str:
    return prompt.split(start, 1)[1].rsplit(end, 1)[0].strip("\n")


class FakeLLM:
    """states: invoice number -> state the 'model' proposes. Records every prompt id it was asked."""

    def __init__(self, states: dict | None = None, confidence: float = 0.8, draft: dict | None = None,
                 email_tags=None):
        self.states, self.confidence = states or DEMO_STATES, confidence
        self.draft, self.email_tags, self.calls = draft, email_tags, []

    def __call__(self, prompt_id: str, prompt: str, schema: dict) -> dict:
        self.calls.append(prompt_id)
        if prompt_id == "extract_email":
            body = _between(prompt, "<<<EMAIL\n", "\nEMAIL>>>")
            tags = self.email_tags(body) if self.email_tags else extract.keyword_tags(body)
            return {"tags": tags, "invoice_numbers": []}
        if prompt_id == "extract_pdf":
            return extract.keyword_pdf(_between(prompt, "<<<DOC\n", "\nDOC>>>"))
        if prompt_id == "diagnose":
            facts = json.loads(re.search(r"Case facts: (\{.*?\})\nEvidence", prompt, re.DOTALL).group(1))
            ids = re.findall(r"^(EV-[0-9a-f]+) \|", prompt, re.MULTILINE)
            state = self.states.get(facts["invoice"], "SILENT_UNKNOWN")
            return {"state": state, "confidence": self.confidence, "cited_evidence_ids": ids[:2],
                    "rationale": f"fake model says {state}"}
        if prompt_id == "draft":
            if self.draft is not None:
                return self.draft
            invoice = re.search(r"invoice: (\S+)", prompt).group(1)
            return {"subject": f"Invoice {invoice}", "body": f"Dear team, a short note about invoice {invoice}. "
                                                              "Regards, Accounts team"}
        raise AssertionError(f"unexpected prompt {prompt_id}")
