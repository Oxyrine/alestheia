"""The public pages: /about, its assets, robots.txt and the 404 page.

Nothing here reads the database. The rule table is rendered from rules.py so the page cannot drift.
The web app uses them with `about.install(app)`.
"""
import os
from functools import lru_cache
from html import escape
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from markupsafe import Markup
from starlette.exceptions import HTTPException

from dlra.rules import RULE_TABLE, rule_text

ASSETS = Path(__file__).parent / "about_assets"
HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Strict-Transport-Security": "max-age=31536000",
    "Content-Security-Policy": "default-src 'self'; frame-src https:; frame-ancestors 'none'; base-uri 'none'",
}


MOODS = {"idle", "read", "propose", "allow", "refuse", "wait"}
MODE_NOTES = {  # keyed by llm.model_state()
    "live": "A language model reads the emails and proposes diagnoses. The rules, gates and payment matcher are code. "
            "The model runs on free tiers and may run out, in which case the rules carry on without it.",
    "exhausted": "A language model normally reads the emails, but today's free budget is spent, so the keyword rules "
                 "read new input until it resets. The rules, gates and payment matcher run as written.",
    "replay": "This server cannot reach a language model right now. It replays the model's saved answers for the demo "
              "inputs, and keyword rules read anything new. The rules, gates and payment matcher run as written.",
    "off": "This site runs without a language model, so keyword and rule signals read the evidence. "
           "The rules, gates and payment matcher run as written.",
}
# (case, invoice, buyer, amount, what happened, state, the step the agent wants, evidence the engine holds,
#  the human card it raises, rule that refuses the step, what it does instead)
# Every refusal and card here is one the engine records for that case; tests/test_about.py checks both against the
# demo database.
CASES = (
    ("K-1041", "INV-1041", "Kaveri Agro Foods", "₹1,18,000",
     "The buyer says the invoice has no purchase order number.", "PAPERWORK",
     "Escalate the overdue invoice",
     ("Buyer’s order number is blank on INV-1041.", "PO-7781 is on file, and delivery note DN-5041 says “Received 8 drums in good order.”",
      "The buyer wrote: “We can’t process INV-1041, PO number missing on invoice.”"),
     ("material_correction", "Approve the corrected invoice before it is reissued."),
     "S-PAPERWORK-F1",
     "Raises a card for the supplier to approve a corrected invoice."),
    ("K-1052", "INV-1052", "Deccan Hardware Mart", "₹86,400",
     "Four of 30 cartons arrived damaged, and a payment reminder is already queued.", "DISPUTE",
     "Send the queued payment reminder",
     ("Delivery note DN-5052: “4 of 30 cartons damaged.”",
      "The buyer wrote: “4 of the 30 cartons in this consignment arrived damaged.”"),
     ("dispute_dossier", "Review the dossier: purchase order, delivery note and the buyer’s email."),
     "H-04",
     "Blocks the reminder, asks the buyer for evidence and gives the supplier a dossier."),
    ("K-882", "INV-882", "Nilvarsha Polymers", "₹4,20,000",
     "“We’ll pay half next week and the rest after month end, if you drop the late fee.”", "CASH_CONSTRAINT",
     "Accept the plan with the late fee waived",
     ("The buyer proposes two instalments of half each, with dates still relative (“next week”, “after month end”).",
      "The plan is conditional on waiving the late fee, which is outside the supplier’s limit."),
     ("out_of_policy_request", "Decide on the fee waiver. The buyer is not told the limit."),
     "L-CONCESSION",
     "Declines the waiver without revealing the supplier’s limit, and asks for exact dates."),
    ("K-1060", "INV-1060", "Sahyadri Retail", "₹1,87,030",
     "A transfer of ₹4,44,860 arrives with no invoice reference, and two sets of invoices fit it.", "PAID_UNMATCHED",
     "Mark the invoice paid",
     ("The buyer reports paying ₹4,44,860 on 20 Nov with ₹7,670 TDS deducted, but no TDS certificate is on file.",
      ("Fit A, favoured: INV-1060 + INV-1061 + INV-1062, net of 2% TDS on the value before GST. It matches the "
       "₹7,670 the buyer reported."),
      "Fit B: INV-1060 (₹1,87,030) + INV-1063 (₹2,57,830), exact gross. It matches the amount but not the TDS."),
     ("ambiguous_allocation", "Choose between the two fits, or ask the buyer for the bank reference."),
     "H-03",
     "Marks nothing paid, shows both fits and asks the buyer for the bank reference."),
    ("K-1077", "INV-1077", "Godhuli Electricals", "₹64,000",
     "An email from a new domain asks to change the accounts address.", "SILENT_UNKNOWN",
     "Ask the buyer one neutral question",
     ("The ledger contact is accounts@godhuli-elec.example.",
      "The email asks us to send invoices and bank details to godhuli.accts@mailbox.example, on a different domain.",
      "The public page lists only the ledger address. Nothing confirms the new one."),
     ("low_conf_contact", "Possible payment-redirection fraud. Verify by phone with the contact you already know."),
     "H-02",
     "Sends nothing to either address and raises a possible payment-redirection card."),
    ("K-1089", "INV-1089", "Konkan Marine Supplies", "₹2,40,000",
     "A buyer with a good payment history goes silent, and a public signal suggests distress.", "SILENT_UNKNOWN",
     "Escalate to collections",
     ("33 of 36 earlier invoices were paid on time.",
      "A public item says headcount is down 30% and a warehouse closed. It proves nothing about this invoice."),
     ("distress_review", "Review before any contact beyond one neutral question."),
     "S-SILENT_UNKNOWN-F2",
     "Asks one neutral question, pauses and sends the case to a person."),
)


def mascot(name: str, mood: str = "idle", size: str = "md") -> Markup:
    """Ledger (the reader) or Gate (the rule check). Decorative: the words beside it carry the meaning."""
    if name not in ("ledger", "gate") or mood not in MOODS:
        raise ValueError(f"unknown mascot or mood: {name} {mood}")
    svg = (ASSETS / "mascots" / f"{name}.svg").read_text(encoding="utf-8")
    return Markup(f'<span class="mascot {name} mood-{mood} m-{size}" aria-hidden="true">{svg}</span>')


def wordmark() -> Markup:
    """The name, drawn stroke by stroke (rebuild with scripts/make_wordmark.py)."""
    return Markup(f'<span class="wordmark">{(ASSETS / "wordmark.svg").read_text(encoding="utf-8")}</span>')


def _entry(demo: bool) -> str:
    primary = ('<a class="cta" href="/demo">Try the demo</a>' if demo
               else '<a class="cta" href="/login">Supplier log in</a>')
    return primary + '<a class="cta secondary" href="#cases">Try to break a rule</a>'


def _rules(rules) -> str:
    return "".join(f"<li>{escape(r.text)} <code>{r.id}</code></li>" for r in rules.values())


def _rule_rows() -> str:
    return "".join(
        f'<tr id="rule-{state}"><th scope="row">{escape(row.label)}</th>'
        f'<td class="allowed" data-label="Allowed"><ul>{_rules(row.allowed)}</ul></td>'
        f'<td class="refused" data-label="Forbidden"><ul>{_rules(row.forbidden)}</ul></td></tr>'
        for state, row in RULE_TABLE.items()
    )


def _sheets(demo: bool) -> str:
    """One sheet per demo case. Complete on its own; about.js shows one at a time."""
    out = []
    for case, number, buyer, amount, happened, state, step, evidence, card, rule, instead in CASES:
        link = (f'<a class="open-case" href="/demo?next=/cases/{case}">Open this case in the demo</a>' if demo else "")
        facts = "".join(f"<li>{escape(e)}</li>" for e in evidence)
        out.append(
            f'<article class="sheet" id="case-{case}" aria-labelledby="h-{case}">'
            f'<div class="paper"><h3 id="h-{case}"><span class="mono">{number}</span> {escape(buyer)}</h3>'
            f'<p class="amount">{amount} unpaid</p><p class="happened">{escape(happened)}</p>'
            f'<p class="diagnosed">Diagnosed as <a href="#rule-{state}">{escape(RULE_TABLE[state].label)}</a></p></div>'
            f'<div class="desk"><p class="wants">Alestheia’s next step would be to<br><strong>{escape(step.lower())}.</strong></p>'
            f'<button type="button" class="try">Make it try</button>'
            f'<div class="verdict" aria-live="polite">{mascot("gate", "refuse", "md")}'
            f'<div><p class="stamp">Refused <code>{rule}</code></p><p>{escape(rule_text(rule))}</p>'
            f'<dl class="facts"><dt>Evidence</dt><dd><ul>{facts}</ul></dd>'
            f'<dt>Human card</dt><dd><code>{card[0]}</code> {escape(card[1])}</dd>'
            f'<dt>Safe next step</dt><dd>{escape(instead)}</dd></dl>{link}</div></div></div></article>'
        )
    return "".join(out)


@lru_cache(maxsize=1)
def _two_parts_facts() -> dict:
    """Run the main-set case 'cash-plan-relative-dates-02' through the real extract, promise and gate code, no model."""
    from eval import run as eval_run
    from eval import world
    case = next(c for c in world.load_cases("main") if c["id"] == "cash-plan-relative-dates-02")
    built, _ = world.build(case, eval_run._deps("keyword"), "keyword")
    snap = world.snapshot(built)
    gross = next(i["gross_paise"] for i in case["invoices"] if i["number"] == case["case_invoice"])
    ask = next(m["text"] for m in snap["messages"] if m["intent"] == "confirmation_request_exact_dates")
    return {"case": case, "promise": snap["promise"], "gross": gross, "ask": ask,
            "email": case["inputs"][-1]["body"], "buyer": case["customer"]["canonical_name"]}


def _rupees(paise: int) -> str:
    return "₹" + format(paise // 100, ",") + (f".{paise % 100:02d}" if paise % 100 else "")


def _two_parts() -> str:
    f = _two_parts_facts()
    p = f["promise"]
    subject, _, body = f["ask"].partition("\n")
    parts = "".join(f"<li><strong>{_rupees(a)}</strong> <span>Date: unresolved</span></li>" for a in p["amounts"])
    return (
        f'<p class="measure">A synthetic case from the main evaluation set: <span class="mono">{escape(f["case"]["case_invoice"])}</span>, '
        f'{escape(f["buyer"])}, {_rupees(f["gross"])} unpaid. Everything below was produced by the real extraction and promise code.</p>'
        f'<div class="sheet"><div class="paper"><h3>The buyer wrote</h3><blockquote>“{escape(f["email"])}”</blockquote>'
        f'<p class="happened">No amounts and no dates.</p></div>'
        f'<div class="desk"><h3>What {wordmark()} records</h3><ol class="parts">{parts}</ol>'
        f'<p>Two equal parts of {_rupees(f["gross"])}. The amounts are Alestheia’s inference and are marked as such. '
        f'Status: <strong>{escape(p["status"].replace("_", " ").lower())}</strong>. Buyer confirmed: <strong>no</strong>.</p>'
        f'<div class="verdict">{mascot("gate", "refuse", "md")}<div><p class="stamp">Not active</p>'
        f'<p>The promise stays inactive until the buyer gives exact dates. '
        f'Replies like “next week” or “after month end” do not count.</p>'
        f'<div class="letter"><p class="label">Sent to the buyer</p><p class="subject">{escape(subject)}</p>'
        f'<p class="body">{escape(body)}</p></div></div></div></div></div>'
    )


def _results_link(demo: bool) -> str:
    return ('<a href="/demo?next=/results">Open the results page</a>.' if demo
            else '<a href="/login">Log in to see the results page</a>.')


def _stubs() -> str:
    return "".join(
        f'<button type="button" class="stub" data-case="{c[0]}" aria-pressed="false"><span class="mono">{c[1]}</span>'
        f'<span>{escape(c[2])}</span></button>' for c in CASES
    )


def _video() -> str:
    url = os.environ.get("ABOUT_VIDEO_URL", "")
    if not url.startswith("https://"):
        return ""
    return (
        '<section aria-labelledby="video-title"><h2 id="video-title">Demo video</h2>'
        f'<iframe src="{escape(url)}" title="Demo video" loading="lazy" allowfullscreen></iframe></section>'
    )


def render(base_url: str, mode: str = "off") -> str:
    demo = os.environ.get("DEMO_MODE") == "1"
    page = (ASSETS / "about.html").read_text(encoding="utf-8")
    values = {
        "base": escape(base_url.rstrip("/")),
        "rule_rows": _rule_rows(),
        "h02": escape(rule_text("H-02")),
        "video": _video(),
        "entry": _entry(demo),
        "mode_note": MODE_NOTES[mode],
        "sheets": _sheets(demo),
        "stubs": _stubs(),
        "two_parts": _two_parts(),
        "results_link": _results_link(demo),
        "demo_caveat": ("The demo sends no email and takes no payment. It does not show how well a language model extracts, "
                        "diagnoses or drafts; the results page is where that is measured."),
        "wordmark": str(wordmark()),
        "ledger": str(mascot("ledger", "propose", "lg")),
        "gate": str(mascot("gate", "refuse", "lg")),
    }
    for key, value in values.items():
        page = page.replace("{{" + key + "}}", value)
    return page


def install(app: FastAPI, model_state=lambda: "off") -> None:
    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.update(HEADERS)
        return response

    @app.get("/about", response_class=HTMLResponse)
    async def about(request: Request):
        # BASE_URL is set in production: behind a proxy the request's own URL says http
        base = os.environ.get("BASE_URL") or os.environ.get("RENDER_EXTERNAL_URL") or str(request.base_url)
        return render(base, model_state())

    for name in ("about.css", "about.js", "mascots.css", "og.png", "favicon.svg", "bricolage.woff2", "instrument-sans.woff2", "pinyon-script.woff2"):
        app.add_api_route(f"/{name}", lambda name=name: FileResponse(ASSETS / name), methods=["GET"])

    @app.get("/robots.txt", response_class=PlainTextResponse)
    async def robots():
        return "User-agent: *\nAllow: /about\nDisallow: /api/\nDisallow: /b/\nDisallow: /cases/\nDisallow: /ops\n"

    @app.exception_handler(HTTPException)
    async def not_found(request: Request, error: HTTPException):
        if error.status_code != 404 or request.url.path.startswith("/api/"):
            return await http_exception_handler(request, error)
        return HTMLResponse((ASSETS / "404.html").read_text(encoding="utf-8"), 404)
