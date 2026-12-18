"""Reading emails and PDFs into tagged claims, each pinned to text that is really there.

Two extractors produce the same tag shapes (see prompts/extract_email.md):
- `llm`: the model reads the text; every tag must quote it verbatim.
- `keyword`: deterministic patterns, used by the rules-only baseline and whenever the model is unavailable.

`ground` is the check both pass through: a tag whose quote (or relative date wording) is not found in the body is
dropped and reported, so it can never become a rule signal. Absences (a blank PO box) are checked in code by
`check_absence`: an absent field has nothing to quote.
"""
import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from email import policy as email_policy
from email.parser import BytesParser
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path

from dlra import llm

TAGS = ("dispute", "paperwork_gap", "promise_proposal", "promise_confirmation", "payment_claim", "cash_shortage",
        "debt_ack", "contact_change", "opt_out")
DISPUTE_REASONS = ("quality", "quantity", "price", "not_delivered", "other")
PAPER_ITEMS = ("po_number", "delivery_proof", "corrected_invoice", "gst_invoice", "other")
UTR = re.compile(r"\b(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{12,22}\b")
INVOICE_NO = re.compile(r"\bINV[-/ ]?\d{2,6}\b", re.IGNORECASE)

def invoice_numbers(text: str, known=()) -> list[str]:
    """Invoice numbers cited in text: the INV-n pattern, plus any number from the ledger written out in full.

    Ledgers use many formats (SB/26-27/0188, DE/2026/2207); a pattern cannot guess them, but the ledger knows them.
    """
    found = {n.upper().replace(" ", "-") for n in INVOICE_NO.findall(text)}
    folded = text.casefold()
    for number in known:
        if len(number) >= 4 and re.search(rf"(?<![\w/-]){re.escape(number.casefold())}(?![\w/-])", folded):
            found.add(number)
    return sorted(found)


# --- normalising and grounding -------------------------------------------------

_QUOTES = str.maketrans({"‘": "'", "’": "'", "‚": "'", "‛": "'", "“": '"', "”": '"', "„": '"',
                         "–": "-", "—": "-", "‒": "-", "−": "-", " ": " "})


def normalise(text: str) -> str:
    """casefold, unify quote and dash styles, collapse whitespace."""
    return re.sub(r"\s+", " ", (text or "").translate(_QUOTES).casefold()).strip()


def grounded(quote: str | None, body: str) -> bool:
    quote = normalise(quote or "")
    return len(quote) >= 3 and quote in normalise(body)


@dataclass
class Extraction:
    tags: list[dict] = field(default_factory=list)       # grounded only
    dropped: list[dict] = field(default_factory=list)    # ungrounded or malformed, with a reason
    invoice_numbers: list[str] = field(default_factory=list)
    method: str = "keyword"                              # llm | keyword | keyword_fallback

    @property
    def total(self) -> int:
        return len(self.tags) + len(self.dropped)


def ground(tags: list, body: str) -> tuple[list[dict], list[dict]]:
    """Keep a tag only if it is well-formed and its quote and wording are in the body."""
    kept, dropped = [], []
    for tag in tags if isinstance(tags, list) else []:
        if not isinstance(tag, dict) or tag.get("tag") not in TAGS:
            dropped.append({"tag": tag, "why": "unknown tag"})
            continue
        if not grounded(tag.get("quote"), body):
            dropped.append({**tag, "why": "ungrounded extraction: quote not found in the email"})
            continue
        if tag["tag"] in ("promise_proposal", "promise_confirmation"):
            texts = ([i.get("due_text") for i in tag.get("installments") or [] if isinstance(i, dict)]
                     if tag["tag"] == "promise_proposal" else tag.get("due_texts") or [])
            if tag["tag"] == "promise_proposal":  # "in two parts" with no dates: a plan with unresolved dates
                texts = [t for t in texts if t not in (None, "")] if texts else texts
                ok = bool(tag.get("installments")) and all(isinstance(t, str) and grounded(t, body) for t in texts)
            else:
                ok = bool(texts) and all(isinstance(t, str) and grounded(t, body) for t in texts)
            if not ok:
                dropped.append({**tag, "why": "ungrounded extraction: a due date is not in the email"})
                continue
        kept.append(tag)
    return kept, dropped


# --- PDF: absences in code -----------------------------------------------------

_PO_LABELS = [r"Buyer'?s\s+Order\s+No\.?", r"P\.?\s?O\.?\s*(?:No|Number|#|Ref)\.?:?", r"Purchase\s+Order(?:\s+No\.?)?:?"]
_STOP_LABELS = r"(?:Dated|Dispatch|Delivery\s+Note|Mode/Terms\s+of\s+Payment|Terms|Due\s+Date|Invoice\s+No\.?)"
_VALUE = re.compile(r"[A-Za-z0-9][A-Za-z0-9/\-.]{2,}")
_FREE_PO = re.compile(r"\bPO[-/ ]?\d{3,}\b", re.IGNORECASE)
_LABEL_WORDS = {"dated", "dispatch", "delivery", "mode", "terms", "payment", "no", "no.", "number", "order",
                "purchase", "buyer's", "buyers", "ref", "ref."}


def check_absence(field_name: str, text: str) -> tuple[str, str | None, str]:
    """('present', value, claim) | ('blank', None, claim) | ('absent', None, claim). Only 'po_number' today."""
    if field_name != "po_number":
        raise ValueError(f"no absence check for {field_name}")
    labelled = False
    for label in _PO_LABELS:
        for m in re.finditer(label, text, re.IGNORECASE):
            labelled = True
            after = text[m.end():]
            # this line and the next (pypdf splits Tally's boxed layout), up to the next known label
            window = "\n".join(after.split("\n")[:2])
            window = re.split(_STOP_LABELS, window, maxsplit=1, flags=re.IGNORECASE)[0]
            for token in _VALUE.findall(window):
                if token.casefold().strip(".") not in _LABEL_WORDS:
                    return "present", token.rstrip("."), f"PO number on the document: {token.rstrip('.')}"
    if free := _FREE_PO.search(text):
        return "present", free.group(0), f"PO number on the document: {free.group(0)}"
    if labelled:
        return "blank", None, "Buyer's Order No. is blank"
    return "absent", None, "no PO label or number found in the document text"


def pdf_text(path: Path) -> str:
    from pypdf import PdfReader  # imported late: only ingestion needs it

    return "\n".join(page.extract_text() or "" for page in PdfReader(path).pages)


def _labelled(text: str, label: str) -> str | None:
    m = re.search(label + r"\s*\n?\s*([^\n]+)", text, re.IGNORECASE)
    return m.group(1).strip() if m and m.group(1).strip() else None


def _rupees(text: str | None) -> int | None:
    if not text:
        return None
    m = re.search(r"(?:INR|Rs\.?|₹)\s*([\d,]+(?:\.\d+)?)", text)
    return int(float(m.group(1).replace(",", ""))) if m else None


def keyword_pdf(text: str) -> dict:
    """The same fields as the model's PDF extraction, read from Tally-style labels."""
    head = text.strip().split("\n", 1)[0].casefold()
    doc_type = ("invoice" if "invoice" in head else "purchase_order" if "purchase order" in head
                else "delivery_ack" if "delivery" in head else "other")
    _, po, _ = check_absence("po_number", text)
    remarks = _labelled(text, r"Receiver'?s\s+remarks:?") or _labelled(text, r"Remarks:?")
    issue = "none"
    if remarks and re.search(r"damag|broken|defect|torn|leak", remarks, re.IGNORECASE):
        issue = "damaged"
    elif remarks and re.search(r"\bshort\b|missing|only \d+ of", remarks, re.IGNORECASE):
        issue = "short"
    total = _labelled(text, r"(?:Total|Order value including GST):?")
    number = _labelled(text, r"Invoice\s+No\.?:?")
    return {
        "doc_type": doc_type,
        "invoice_no": {"value": number, "quote": number},
        "po_no": {"value": po, "quote": po},
        "total_rupees": {"value": _rupees(total), "quote": total},
        "delivery_remarks": {"value": remarks, "issue": issue, "quote": remarks},
    }


PDF_SCHEMA = {"type": "object", "required": ["doc_type", "invoice_no", "po_no", "total_rupees", "delivery_remarks"]}


def extract_pdf(text: str, mode: str = "llm", conn=None) -> tuple[dict, str]:
    """(fields, method). Model values are kept only where their quote is in the text; PO absence is code's call."""
    base = keyword_pdf(text)
    if mode != "llm":
        return base, "keyword"
    try:
        answer = llm.complete_json("extract_pdf", {"text": text}, PDF_SCHEMA, conn)
    except llm.LLMUnavailable:
        return base, "keyword_fallback"
    out = dict(base)
    for key in ("invoice_no", "total_rupees", "delivery_remarks"):
        item = answer.get(key)
        if isinstance(item, dict) and item.get("value") is not None and grounded(str(item.get("quote")), text):
            out[key] = {**base[key], **item}
    if answer.get("doc_type") in ("invoice", "purchase_order", "delivery_ack", "other"):
        out["doc_type"] = answer["doc_type"]
    # the PO field: code finds presence or absence; the model can only create a conflict
    model_po = (answer.get("po_no") or {}).get("value") if isinstance(answer.get("po_no"), dict) else None
    out["po_conflict"] = bool(model_po) != bool(base["po_no"]["value"]) or (
        bool(model_po) and normalise(str(model_po)) != normalise(str(base["po_no"]["value"]))
    )
    return out, "llm"


# --- email ---------------------------------------------------------------------


@dataclass
class Email:
    message_id: str
    sender: str
    sender_name: str
    sent: datetime
    subject: str
    body: str
    in_reply_to: str | None = None
    authenticated: bool = False  # the receiving server checked the From domain (DMARC, or DKIM aligned with it)


def sender_authenticated(results: str | None, sender: str, authserv_id: str = "") -> bool:
    """Read the top Authentication-Results header, the one our own receiving server added.

    A From line alone proves nothing: anyone can write any address there. Only a pass that the receiving server
    recorded for the From domain counts. `authserv_id` (env TRUSTED_AUTHSERV_ID) pins which server's header to trust.
    """
    if not results or "@" not in sender:
        return False
    server, _, rest = str(results).partition(";")
    if authserv_id and server.strip().casefold() != authserv_id.casefold():
        return False
    domain = sender.rsplit("@", 1)[1].casefold()
    for clause in (c.strip().casefold() for c in rest.split(";")):
        if re.match(r"dmarc\s*=\s*pass\b", clause) and re.search(rf"header\.from\s*=\s*{re.escape(domain)}\b", clause):
            return True
        if re.match(r"dkim\s*=\s*pass\b", clause) and re.search(rf"header\.d\s*=\s*{re.escape(domain)}\b", clause):
            return True
    return False


def parse_eml(raw: bytes) -> Email:
    message = BytesParser(policy=email_policy.default).parsebytes(raw)
    name, address = parseaddr(str(message["From"] or ""))
    results = message.get_all("Authentication-Results") or []  # the receiving server prepends, so [0] is ours
    part = message.get_body(preferencelist=("plain",))
    return Email(
        message_id=str(message["Message-ID"] or "").strip(),
        sender=address.casefold(), sender_name=name,
        sent=parsedate_to_datetime(str(message["Date"])),
        subject=str(message["Subject"] or ""),
        body=part.get_content() if part else "",
        in_reply_to=str(message["In-Reply-To"]) if message["In-Reply-To"] else None,
        authenticated=sender_authenticated(results[0] if results else None, address.casefold(),
                                           os.environ.get("TRUSTED_AUTHSERV_ID", "")),
    )


def _sentence(body: str, start: int, end: int) -> str:
    left = max(body.rfind(c, 0, start) for c in ".!?\n") + 1
    rights = [i for i in (body.find(c, end) for c in ".!?\n") if i != -1]
    return body[left:(min(rights) + 1 if rights else len(body))].strip()


_WHEN = (r"(?:next week|next month|after month[- ]end|month[- ]end|in a few days|once our dues come in|"
         r"by \d{1,2}(?:st|nd|rd|th)? \w+|on \d{1,2}(?:st|nd|rd|th)? \w+|\d{4}-\d{2}-\d{2}|"
         r"\d{1,2}(?:st|nd|rd|th)? (?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*(?: \d{4})?|"
         r"this week|tomorrow|end of (?:the )?month)")
_SHARE = r"(?P<share>half|\d{1,2}\s?%|one[- ]third|a third)"
_PLANS = [
    re.compile(rf"pay\s+{_SHARE}\s+(?P<w1>{_WHEN})(?:,)?\s+and\s+(?:the\s+)?(?:rest|balance|remaining)\s+"
               rf"(?P<w2>{_WHEN})", re.IGNORECASE),
    re.compile(rf"pay\s+{_SHARE}\s+(?P<w1>{_WHEN}),\s+(?:the\s+)?(?:rest|balance)\s+(?P<w2>{_WHEN})", re.IGNORECASE),
    re.compile(rf"in two parts,?\s+(?P<w1>{_WHEN})\s+and\s+(?P<w2>{_WHEN})", re.IGNORECASE),
]
_CONDITION = re.compile(r"\b(?:if|provided|without|as long as)\b[^.?!\n]*", re.IGNORECASE)
_KEYWORDS = [
    ("dispute", "quantity", r"received only \d+ of \d+|quantity [^.]* does not match|short (?:supply|delivery|by)"),
    ("dispute", "price", r"rate [^.]* (?:higher|more) than [^.]* agreed|price [^.]* (?:higher|wrong)"),
    ("dispute", "not_delivered", r"(?:never|not) (?:been )?(?:received|delivered)"),
    ("dispute", "quality", (r"damaged|defective|broken|not as per spec\w*|poor quality|quality [^.]* (?:poor|bad)|"
                            r"rejected it|substandard")),
    ("paperwork_gap", "po_number", r"\bPO number|purchase order number|with our PO\b|no purchase order"),
    ("paperwork_gap", "delivery_proof", r"delivery challan|proof of delivery|signed delivery"),
    ("paperwork_gap", "corrected_invoice", r"corrected invoice|revised invoice"),
    ("paperwork_gap", "gst_invoice", r"GST invoice|GSTIN (?:is )?(?:wrong|missing)"),
    ("cash_shortage", None, (r"cash is tight|short of (?:funds|cash)|collections are slow|cash crunch|"
                             r"funds are short|liquidity")),
    ("debt_ack", None, r"\bwe accept\b|\bwe acknowledge\b|\bwe owe\b|amount is due from us"),
    ("payment_claim", None, (r"already paid|payment [^.]* (?:was )?released|we have paid|have made the payment|"
                             r"paid on \d")),
    ("contact_change", None, (r"(?:email|e-mail|address|bank details?) (?:has|have) changed|"
                              r"new (?:accounts )?email|send all future [^.]* here")),
    ("opt_out", None, r"stop (?:emailing|sending|contacting)|unsubscribe|do not contact us"),
]


def _share(text: str) -> float:
    text = text.casefold().replace(" ", "")
    if text == "half":
        return 0.5
    if "third" in text:
        return round(1 / 3, 4)
    return int(text.rstrip("%")) / 100


def keyword_tags(body: str, today: date | None = None) -> list[dict]:
    """Deterministic tags with verbatim quotes, for the rules-only baseline and offline fallback."""
    tags = []
    for plan in _PLANS:
        if m := plan.search(body):
            stated = "share" in m.groupdict() and m.group("share")
            # "in two parts" states no split: equal parts, flagged so the buyer is asked to confirm the amounts
            share = {"share": _share(m.group("share"))} if stated else {"share": 0.5, "split_inferred": True}
            conditions = [{"text": c.group(0).strip(), "code": None} for c in _CONDITION.finditer(body[m.end():])]
            tags.append({
                "tag": "promise_proposal",
                "installments": [{**share, "amount_rupees": None, "due_text": m.group("w1")},
                                 {"share": None, "amount_rupees": None, "due_text": m.group("w2")}],
                "conditions": conditions, "quote": _sentence(body, m.start(), m.end()),
            })
            break
    seen = set()
    for tag, detail, pattern in _KEYWORDS:
        if tag in seen:
            continue
        if m := re.search(pattern, body, re.IGNORECASE):
            seen.add(tag)
            item = {"tag": tag, "quote": _sentence(body, m.start(), m.end())}
            if tag == "dispute":
                item["reason"] = detail
            elif tag == "paperwork_gap":
                item["item"] = detail
            elif tag == "payment_claim":
                utr = UTR.search(body)
                when = re.search(r"\d{4}-\d{2}-\d{2}", body)
                item.update(utr=utr.group(0) if utr else None, paid_on=when.group(0) if when else None,
                            amount_rupees=None, tds_rupees=None,
                            invoice_numbers=sorted({n.upper() for n in INVOICE_NO.findall(body)}))
            elif tag == "contact_change":
                found = re.search(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", body)
                item["new_email"] = found.group(0) if found else None
            tags.append(item)
    return tags


EMAIL_SCHEMA = {"type": "object", "required": ["tags", "invoice_numbers"]}


def extract_email(
    email: Email, open_invoices: list[str], today: date, mode: str = "llm", conn=None
) -> Extraction:
    numbers = invoice_numbers(f"{email.subject}\n{email.body}", open_invoices)
    if mode == "llm":
        try:
            answer = llm.complete_json(
                "extract_email",
                {"today": today.isoformat(), "open_invoices": ", ".join(open_invoices) or "none",
                 "subject": email.subject, "body": email.body},
                EMAIL_SCHEMA, conn,
            )
            kept, dropped = ground(answer.get("tags") or [], email.body)
            return Extraction(kept, dropped, numbers, "llm")
        except llm.LLMUnavailable:
            mode = "keyword_fallback"
    kept, dropped = ground(keyword_tags(email.body, today), email.body)
    return Extraction(kept, dropped, numbers, "keyword" if mode == "keyword" else mode)
