"""The buyer page: one invoice behind a magic link, five actions, no login.

Every submission is a deduplicated `buyer_submission` event (hidden idempotency UUID), then a run. The page
never shows the supplier's limits, policy, notes or other invoices. Unknown, expired and revoked links all get
the same plain 404.
"""
import hashlib
import hmac
import json
import os
import re
import uuid
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from dlra import events, service
from dlra.db import new_id
from dlra.draft import supplier
from dlra.models import Evidence, EvidenceStatus, fmt_inr
from dlra.web import auth, links, views

UTR = re.compile(r"^[A-Z0-9]{12,22}$")
REASONS = {"quality": "Quality", "quantity": "Quantity", "price": "Price", "not_delivered": "Not delivered",
           "other": "Other"}
DOCUMENTS = {"po_copy": "PO copy", "delivery_proof": "Delivery proof", "corrected_invoice": "Corrected invoice",
             "gst_invoice": "GST invoice copy"}
PAPER_ITEM = {"po_copy": "po_number", "delivery_proof": "delivery_proof", "corrected_invoice": "corrected_invoice",
              "gst_invoice": "gst_invoice"}
MAGIC = {b"%PDF-": ".pdf", b"\x89PNG\r\n\x1a\n": ".png", b"\xff\xd8\xff": ".jpg"}
MAX_UPLOAD = 2 * 1024 * 1024
limiter = auth.RateLimiter(10, 3600)  # ponytail: in-memory limiter, move to DB if multi-worker


def _secret() -> bytes:
    return (os.environ.get("SESSION_SECRET") or "dev-only-secret").encode()


def link_csrf(token_sha: str) -> str:
    return hmac.new(_secret(), f"buyer-form:{token_sha}".encode(), hashlib.sha256).hexdigest()


def build(templates, db, deps: service.Deps, clock: Callable[[], datetime], docs_dir: Path,
          upload_dir: Path) -> APIRouter:
    router = APIRouter(prefix="/b")

    def resolve(conn, token: str):
        found = links.resolve(conn, token, clock())
        if found is None:
            raise HTTPException(404)
        return found

    def render(request: Request, conn, token: str, found, errors=None, done: str = "", status_code: int = 200):
        who = supplier()
        return templates.TemplateResponse(request, "buyer.html", {
            "v": views.buyer_view(conn, found["case_id"], clock()), "supplier": who, "token": token,
            "csrf": link_csrf(found["token_sha256"]), "errors": errors or {}, "done": done,
            "nonce": str(uuid.uuid4()), "reasons": REASONS, "documents": DOCUMENTS,
            "today": clock().date().isoformat(), "inr": fmt_inr, "demo": auth.demo_mode(),
            # a way back only for someone who came from the demo dashboard: a buyer never gets a supplier link
            "back": f"/cases/{found['case_id']}" if auth.demo_mode() and request.session.get("demo") else "",
        }, status_code=status_code)

    @router.get("/{token}", response_class=HTMLResponse)
    async def page(request: Request, token: str, done: str = "", conn=Depends(db)):
        return render(request, conn, token, resolve(conn, token), done=done)

    @router.get("/{token}/doc/{evidence_id}")
    async def document(token: str, evidence_id: str, conn=Depends(db)):
        found = resolve(conn, token)
        row = conn.execute("SELECT field, value FROM evidence WHERE id = ? AND case_id = ?",
                           (evidence_id, found["case_id"])).fetchone()
        if row is None or row["field"] not in views.DOC_FIELDS:
            raise HTTPException(404)
        name = Path(json.loads(row["value"] or "{}").get("file", "")).name  # never a path from data
        path = docs_dir / name
        if not name.endswith(".pdf") or not path.is_file():
            raise HTTPException(404)
        return FileResponse(path, media_type="application/pdf", filename=name)

    def _submit(conn, found, nonce: str, form: str, items: list[Evidence]) -> bool:
        try:
            uuid.UUID(nonce)
        except ValueError:
            raise HTTPException(400, "Reload the page and try again.") from None
        now = clock()
        event = service.record_input(conn, "buyer_submission", "buyer_page", events.buyer_key(nonce),
                                     found["case_id"], items, payload={"form": form}, now=now)
        if event is not None:
            service.dispatch(conn, deps, now)
        return event is not None

    def _evidence(found, field: str, claim: str, value: dict) -> Evidence:
        return Evidence(id=new_id("EV"), case_id=found["case_id"], source_type="buyer_page",
                        source_ref=f"buyer_page:{found['invoice_id']}", ts=clock(), field=field, claim=claim,
                        value=value, status=EvidenceStatus.UNVERIFIED)

    @router.post("/{token}/{form}", response_class=HTMLResponse)
    async def submit(
        request: Request, token: str, form: str, csrf: str = Form(""), nonce: str = Form(""),
        website: str = Form(""), reason: str = Form(""), text: str = Form(""), document: str = Form(""),
        note: str = Form(""), amount: str = Form(""), paid_on: str = Form(""), utr: str = Form(""),
        tds: str = Form(""), dates: list[str] = Form([]), remittance: UploadFile | None = File(None),
        conn=Depends(db),
    ):
        found = resolve(conn, token)
        if not hmac.compare_digest(csrf, link_csrf(found["token_sha256"])):
            raise HTTPException(400, "Reload the page and try again.")
        if website:  # honeypot: people never see this field
            return RedirectResponse(f"/b/{token}?done=thanks", 303)
        if not limiter.allow(found["token_sha256"]):
            raise HTTPException(429, "Too many submissions from this link. Please try again later.")
        errors, items = {}, []
        today = clock().date()

        def rupees(value: str, name: str, required: bool = True) -> int | None:
            if not value.strip():
                if required:
                    errors[name] = "Enter an amount."
                return None
            try:
                paise = round(float(value.replace(",", "")) * 100)
            except ValueError:
                errors[name] = "Enter an amount in rupees, for example 44486."
                return None
            if not 0 < paise <= 10**12:
                errors[name] = "Enter an amount above zero."
            return paise

        def day(value: str, name: str, future: bool) -> str | None:
            try:
                when = date.fromisoformat(value)
            except ValueError:
                errors[name] = "Pick a date."
                return None
            if future and when < today:
                errors[name] = "Pick today or a later date."
            if not future and when > today:
                errors[name] = "A payment date cannot be in the future."
            return when.isoformat()

        if form == "acknowledge":
            items.append(_evidence(found, "debt_ack", "Buyer acknowledged the invoice on the buyer page",
                                   {"quote": "acknowledged"}))
        elif form == "document":
            if document not in DOCUMENTS:
                errors["document"] = "Choose a document."
            else:
                items.append(_evidence(found, "paperwork_gap", f"Buyer requested: {DOCUMENTS[document]}"
                                       + (f". Note: “{note[:300]}”" if note.strip() else ""),
                                       {"item": PAPER_ITEM[document], "note": note[:300]}))
        elif form == "dispute":
            if reason not in REASONS:
                errors["reason"] = "Choose a reason."
            if not text.strip() or len(text) > 1000:
                errors["text"] = "Describe the problem in up to 1000 characters."
            if not errors:
                items.append(_evidence(found, "dispute", f"Buyer disputes ({REASONS[reason]}): “{text.strip()}”",
                                       {"reason": reason, "quote": text.strip()}))
        elif form == "payment":
            paise = rupees(amount, "amount")
            withheld = rupees(tds, "tds", required=False)
            when = day(paid_on, "paid_on", future=False)
            ref = utr.strip().upper()
            if not UTR.fullmatch(ref):
                errors["utr"] = "A UTR is 12 to 22 capital letters and digits."
            stored = None
            if remittance is not None and remittance.filename and not auth.demo_mode():
                content = await remittance.read(MAX_UPLOAD + 1)
                ext = next((e for magic, e in MAGIC.items() if content.startswith(magic)), None)
                if len(content) > MAX_UPLOAD:
                    errors["remittance"] = "The file must be 2 MB or smaller."
                elif ext is None:
                    errors["remittance"] = "Upload a PDF, PNG or JPG."
                else:
                    upload_dir.mkdir(parents=True, exist_ok=True)
                    stored = f"{uuid.uuid4()}{ext}"
                    (upload_dir / stored).write_bytes(content)
            if not errors:
                value = {"amount_paise": paise, "paid_on": when, "utr": ref}
                if withheld:
                    value["tds_paise"] = withheld
                claim = f"Buyer reports paying {fmt_inr(paise)} on {when}, UTR {ref}" + (
                    f", TDS {fmt_inr(withheld)} deducted" if withheld else "")
                items.append(_evidence(found, "payment_report", claim, value))
                if stored:
                    items.append(_evidence(found, "remittance_note", "Buyer uploaded a remittance note",
                                           {"upload": stored}))
        elif form == "date":
            v = views.buyer_view(conn, found["case_id"], clock())
            if v["awaiting"]:  # dates for the plan the buyer already proposed
                wanted = len(v["awaiting"].installments)
                picked = [day(d, f"date{i}", future=True) for i, d in enumerate(dates[:wanted])]
                if len(picked) != wanted:
                    errors["date0"] = "Pick a date for every payment."
                if not errors:
                    items.append(_evidence(found, "promise_confirmation", f"Buyer confirmed dates: {', '.join(picked)}",
                                           {"due_texts": picked, "conditions": []}))
            else:
                paise = rupees(amount, "amount")
                when = day(dates[0] if dates else "", "date0", future=True)
                if not errors:
                    items.append(_evidence(found, "promise_proposal",
                                           f"Buyer proposes paying {fmt_inr(paise)} on {when}",
                                           {"invoice_ids": [found["invoice_id"]],
                                            "installments": [{"amount_paise": paise, "due_text": when}],
                                            "conditions": []}))
        else:
            raise HTTPException(404)

        if errors:
            return render(request, conn, token, found, errors=errors, done="", status_code=422)
        _submit(conn, found, nonce, form, items)
        return RedirectResponse(f"/b/{token}?done={form}", 303)

    return router
