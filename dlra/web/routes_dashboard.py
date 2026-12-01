"""The supplier dashboard: overview, case view, Ops card stack, rules, event log, results. Login required."""
import json
import os
from collections.abc import Callable
from datetime import datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from dlra import engine, loader, service
from dlra.db import new_id
from dlra.draft import supplier, template
from dlra.integrations import razorpay
from dlra.models import Action, Diagnosis, Evidence, EvidenceStatus, PromiseStatus, State
from dlra.policy import ProposedAction, authorise
from dlra.web import auth, links, views

reset_limiter = auth.RateLimiter(3, 3600)


def local_path(target: str, fallback: str) -> str:
    """Only a path on this site: never //host, and no backslash that a browser would read as a slash."""
    ok = target.startswith("/") and not target.startswith("//") and "\\" not in target
    return target if ok else fallback


def build(templates, db, deps: service.Deps, clock: Callable[[], datetime],
          reset: Callable[[], None]) -> APIRouter:
    router = APIRouter()
    supplier_only = [Depends(auth.require_supplier)]

    def page(request: Request, name: str, **context) -> HTMLResponse:
        return templates.TemplateResponse(request, name, {"csrf": auth.csrf_token(request), **context})

    @router.get("/login", response_class=HTMLResponse)
    async def login_form(request: Request, next: str = "/"):
        return page(request, "login.html", next=local_path(next, "/"),
                    configured=bool(auth.configured_hash()), error="")

    @router.post("/login")
    async def login(request: Request, password: str = Form(""), next: str = Form("/"), csrf: str = Form("")):
        auth.check_csrf(request, csrf)
        target = local_path(next, "/")
        client = request.client.host if request.client else "?"
        if not auth.login_limiter.allow(client):
            return page(request, "login.html", next=target, configured=True,
                        error="Too many attempts. Wait a minute and try again.")
        stored = auth.configured_hash()
        if not stored or not auth.verify_password(password, stored):
            return page(request, "login.html", next=target, configured=bool(stored), error="That password is wrong.")
        request.session.clear()
        request.session["user"] = "supplier"
        return RedirectResponse(target, 303)

    @router.post("/logout")
    async def logout(request: Request, csrf: str = Form("")):
        auth.check_csrf(request, csrf)
        request.session.clear()
        return RedirectResponse("/login", 303)

    def demo_only() -> None:
        if not auth.demo_mode():
            raise HTTPException(404)

    @router.get("/demo", dependencies=[Depends(demo_only)])
    async def enter_demo(request: Request, next: str = "/"):
        """A GET so the static /about page can link here. The most a forged link can do is open the public demo."""
        if not auth.is_supplier(request):  # a signed-in supplier keeps their own session
            request.session.clear()
            request.session.update(user="supplier", demo=True)
        target = local_path(next, "/")
        return RedirectResponse("/?tour=1" if target == "/" else target, 303)

    @router.post("/demo/reset", dependencies=[Depends(demo_only), *supplier_only])
    async def reset_demo(request: Request, csrf: str = Form("")):
        auth.check_csrf(request, csrf)
        if reset_limiter.allow("demo"):
            reset()
            request.session["flash"] = "The demo data is back to its starting point."
        else:
            request.session["flash"] = "The demo was reset recently. Try again later."
        return RedirectResponse("/", 303)

    @router.post("/cases/{case_id}/buyer-demo", dependencies=[Depends(demo_only), *supplier_only])
    async def play_buyer(request: Request, case_id: str, csrf: str = Form(""), conn=Depends(db)):
        auth.check_csrf(request, csrf)
        return RedirectResponse(f"/b/{links.create(conn, _case(conn, case_id)['invoice'].id, clock())}", 303)

    @router.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse)
    async def overview(request: Request, conn=Depends(db)):
        if not auth.is_supplier(request):  # visitors land on the public page; it links to the login
            return RedirectResponse("/about", 307)
        return page(request, "overview.html", data=views.overview(conn), flash=request.session.pop("flash", ""))

    def _case(conn, case_id: str) -> dict:
        try:
            return views.case_view(conn, case_id, clock())
        except KeyError:
            raise HTTPException(404) from None

    @router.get("/cases/{case_id}", response_class=HTMLResponse, dependencies=supplier_only)
    async def case(request: Request, case_id: str, conn=Depends(db)):
        data = _case(conn, case_id)
        new_link = request.session.pop("new_link", None)
        return page(request, "case.html", v=data, rules=views.rule_tables(), new_link=new_link,
                    links=links.for_invoice(conn, data["invoice"].id), now=clock(),
                    flash=request.session.pop("flash", ""))

    @router.get("/cases/{case_id}/panels", response_class=HTMLResponse, dependencies=supplier_only)
    async def panels(request: Request, case_id: str, conn=Depends(db)):
        return page(request, "_case_panels.html", v=_case(conn, case_id), rules=views.rule_tables(), now=clock())

    @router.post("/cases/{case_id}/link", dependencies=supplier_only)
    async def make_link(request: Request, case_id: str, csrf: str = Form(""), conn=Depends(db)):
        auth.check_csrf(request, csrf)
        data = _case(conn, case_id)
        token = links.create(conn, data["invoice"].id, clock())
        base = (os.environ.get("BASE_URL") or str(request.base_url)).rstrip("/")
        url = f"{base}/b/{token}"
        who = supplier()
        _, intro = template("buyer_intro", {"invoice": data["invoice"].number, "buyer": data["customer"].canonical_name,
                                            "supplier": who["name"], "supplier_email": who["email"], "link": url})
        request.session["new_link"] = {"url": url, "intro": intro}  # shown once, never stored in clear
        return RedirectResponse(f"/cases/{case_id}#links", 303)

    @router.post("/cases/{case_id}/link/{digest}/revoke", dependencies=supplier_only)
    async def revoke_link(request: Request, case_id: str, digest: str, csrf: str = Form(""), conn=Depends(db)):
        auth.check_csrf(request, csrf)
        links.revoke(conn, digest)
        return RedirectResponse(f"/cases/{case_id}#links", 303)

    @router.post("/cases/{case_id}/payment-link", dependencies=supplier_only)
    async def payment_link(request: Request, case_id: str, csrf: str = Form(""), conn=Depends(db)):
        """A Razorpay test link for the next confirmed instalment, only if policy permits PAYMENT_LINK."""
        auth.check_csrf(request, csrf)
        if auth.demo_mode():
            request.session["flash"] = "Payment links are off in the public demo."
            return RedirectResponse(f"/cases/{case_id}", 303)
        now = clock()
        bundle = loader.load_bundle(conn, case_id, now)
        row = conn.execute("SELECT state, diagnosis FROM cases WHERE id = ?", (case_id,)).fetchone()
        promise = bundle.promise
        if not row["diagnosis"] or not promise or promise.status != PromiseStatus.ACTIVE:
            request.session["flash"] = "Payment links are only for a confirmed, active promise."
            return RedirectResponse(f"/cases/{case_id}", 303)
        context = engine.context_for(bundle, Diagnosis.model_validate_json(row["diagnosis"]), State(row["state"]),
                                     deps.policy, now)
        verdict = authorise(context, ProposedAction(action=Action.PAYMENT_LINK))
        if not verdict.allowed:
            request.session["flash"] = f"Refused: {verdict.rule_id} {verdict.reason}"
            return RedirectResponse(f"/cases/{case_id}", 303)
        paid = bundle.facts.confirmed_paid.get(bundle.invoice.id, 0)
        amount, covered = 0, 0
        for item in promise.installments:
            covered += item.amount_paise
            if paid < covered:
                amount = covered - paid
                break
        try:
            made = razorpay.create_payment_link(amount, bundle.invoice.number, case_id,
                                                f"Instalment for invoice {bundle.invoice.number}")
        except (razorpay.RazorpayError, OSError) as error:
            request.session["flash"] = f"Payment link not created: {error}"
            return RedirectResponse(f"/cases/{case_id}", 303)
        service.record_input(conn, "evidence_changed", "razorpay", f"rzp-link:{made['id']}", case_id, [Evidence(
            id=new_id("EV"), case_id=case_id, source_type="razorpay", source_ref=made["short_url"] or "", ts=now,
            field="payment_link", claim=f"Test-mode payment link for {views.inr(amount)}", value=made,
            status=EvidenceStatus.VERIFIED,
        )], now=now)
        request.session["flash"] = f"Test-mode payment link created: {made['short_url']}"
        return RedirectResponse(f"/cases/{case_id}", 303)

    @router.get("/ops", response_class=HTMLResponse, dependencies=supplier_only)
    async def ops(request: Request, conn=Depends(db)):
        return page(request, "ops.html", cards=views.open_cards(conn), flash=request.session.pop("flash", ""))

    @router.post("/ops/cards/{card_id}", dependencies=supplier_only)
    async def decide(
        request: Request, card_id: str, decision: str = Form(...), note: str = Form("", max_length=1000),
        candidate: int | None = Form(None), accept_tds: bool = Form(False), email: str = Form(""),
        close_dispute: bool = Form(False), pause: bool = Form(False), csrf: str = Form(""),
        back: str = Form("/ops"), conn=Depends(db),
    ):
        auth.check_csrf(request, csrf)
        options = {k: v for k, v in {"candidate": candidate, "accept_tds": accept_tds, "email": email,
                                     "close_dispute": close_dispute, "pause": pause}.items() if v not in (None, "", False)}
        now = clock()
        try:
            service.decide_card(conn, card_id, decision, deps, now, note, options=options)
            service.dispatch(conn, deps, now)
            request.session["flash"] = f"Recorded: {decision}. The case has been re-run."
        except KeyError:
            raise HTTPException(404) from None
        except service.DecisionError as error:
            request.session["flash"] = f"Not recorded: {error}"
        return RedirectResponse(local_path(back, "/ops"), 303)

    @router.get("/rules", response_class=HTMLResponse, dependencies=supplier_only)
    async def rules(request: Request):
        return page(request, "rules.html", rules=views.rule_tables(), limits=deps.policy.limits, policy=deps.policy)

    @router.get("/events", response_class=HTMLResponse, dependencies=supplier_only)
    async def event_log(request: Request, kind: str = "", case: str = "", conn=Depends(db)):
        rows = conn.execute(
            "SELECT * FROM events WHERE (?1 = '' OR kind = ?1) AND (?2 = '' OR case_id = ?2) ORDER BY rowid DESC "
            "LIMIT 500", (kind, case),
        ).fetchall()
        kinds = [r[0] for r in conn.execute("SELECT DISTINCT kind FROM events ORDER BY kind")]
        return page(request, "events.html", rows=rows, kinds=kinds, kind=kind, case=case,
                    payload=lambda p: json.dumps(json.loads(p), ensure_ascii=False)[:240])

    @router.get("/results", response_class=HTMLResponse, dependencies=supplier_only)
    async def results(request: Request):
        return page(request, "results.html", report=views.results())

    return router
