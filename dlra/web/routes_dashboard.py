"""The supplier dashboard: overview, case view, Ops card stack, rules, event log, results. Login required.

Reading needs any role; each write names the permission it needs (web/auth.py)."""
import json
from collections.abc import Callable
from datetime import datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from dlra import engine, loader, service
from dlra.db import new_id, utc_iso
from dlra.draft import supplier, template
from dlra.integrations import razorpay
from dlra.models import Action, Diagnosis, Evidence, EvidenceStatus, PromiseStatus, State
from dlra.policy import ProposedAction, authorise
from dlra.web import accounts, auth, links, views

reset_limiter = auth.RateLimiter(3, 3600)


def local_path(target: str, fallback: str) -> str:
    """Only a path on this site: never //host, and no backslash that a browser would read as a slash."""
    ok = target.startswith("/") and not target.startswith("//") and "\\" not in target
    return target if ok else fallback


def build(templates, db, deps: service.Deps, clock: Callable[[], datetime],
          reset: Callable[[], None]) -> APIRouter:
    router = APIRouter()
    signed_in = [Depends(auth.require())]
    worker = Depends(auth.require("work"))

    def page(request: Request, name: str, **context) -> HTMLResponse:
        return templates.TemplateResponse(request, name, {"csrf": auth.csrf_token(request), **context})

    def _has_people(request: Request) -> bool:
        with accounts.opened(request.app.state.staff_accounts) as conn:
            return bool(accounts.people(conn))

    @router.get("/login", response_class=HTMLResponse)
    async def login_form(request: Request, next: str = "/"):
        return page(request, "login.html", next=local_path(next, "/"),
                    configured=_has_people(request), error="", email="")

    @router.post("/login")
    async def login(request: Request, email: str = Form("", max_length=254), password: str = Form("", max_length=1000),
                    next: str = Form("/"), csrf: str = Form("")):
        auth.check_csrf(request, csrf)
        target, email = local_path(next, "/"), email.strip()

        def again(error: str) -> HTMLResponse:
            return page(request, "login.html", next=target, configured=True, error=error, email=email)

        client = request.client.host if request.client else "?"
        if not auth.address_limiter.allow(client) or not auth.login_limiter.allow(email.casefold()):
            return again("Too many attempts. Wait a minute and try again.")
        # always the staff file, even if this browser was in the demo a moment ago
        with accounts.opened(request.app.state.staff_accounts) as conn:
            user = accounts.by_email(conn, email)
            known = user is not None and user["active"] and user["password_hash"]
            if not auth.verify_password(password, user["password_hash"] if known else auth.UNKNOWN) or not known:
                if known:
                    accounts.log(conn, user["id"], "sign_in_failed", clock())
                return again("That email and password do not match.")
            conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (utc_iso(clock()), user["id"]))
            accounts.log(conn, user["id"], "signed_in", clock())
        auth.sign_in(request, user)
        return RedirectResponse(target, 303)

    @router.post("/logout")
    async def logout(request: Request, csrf: str = Form("")):
        auth.check_csrf(request, csrf)
        request.session.clear()
        return RedirectResponse("/login", 303)

    def demo_only() -> None:
        if not auth.demo_mode():
            raise HTTPException(404)

    def _view_as(request: Request, role: str) -> None:
        with accounts.opened(request.app.state.demo_accounts) as conn:
            user = accounts.get(conn, f"U-demo-{role}")
        if user is None:
            raise HTTPException(404)
        auth.sign_in(request, user, demo=True)

    @router.post("/demo/role", dependencies=[Depends(demo_only), *signed_in])
    async def view_as(request: Request, role: str = Form(""), csrf: str = Form("")):
        auth.check_csrf(request, csrf)
        if not request.session.get("demo"):  # staff have one role: their own
            raise auth.Denied
        lookups = request.session.get("lookups", 0)  # switching role must not refill the live-lookup allowance
        _view_as(request, role)
        request.session["lookups"] = lookups
        request.session["flash"] = f"You are viewing the demo as {role}."
        return RedirectResponse("/", 303)

    @router.get("/demo", dependencies=[Depends(demo_only)])
    async def enter_demo(request: Request, next: str = "/"):
        """A GET so the static /about page can link here. The most a forged link can do is open the public demo."""
        if auth.current_user(request) is None:  # someone signed in keeps their own session
            _view_as(request, "admin")
        target = local_path(next, "/")
        return RedirectResponse("/?tour=1" if target == "/" else target, 303)

    @router.post("/demo/reset", dependencies=[Depends(demo_only)])
    async def reset_demo(request: Request, csrf: str = Form(""), user=Depends(auth.require())):
        auth.check_csrf(request, csrf)
        if not request.session.get("demo") and not auth.can(user, "people"):
            raise auth.Denied
        if reset_limiter.allow("demo"):
            reset()
            request.session["flash"] = "The demo data is back to its starting point."
        else:
            request.session["flash"] = "The demo was reset recently. Try again later."
        return RedirectResponse("/", 303)

    @router.post("/cases/{case_id}/buyer-demo", dependencies=[Depends(demo_only), worker])
    async def play_buyer(request: Request, case_id: str, csrf: str = Form(""), conn=Depends(db)):
        auth.check_csrf(request, csrf)
        return RedirectResponse(f"/b/{links.create(conn, _case(conn, case_id)['invoice'].id, clock())}", 303)

    @router.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse)
    async def overview(request: Request, owner: str = "", conn=Depends(db), team=Depends(auth.team)):
        user = auth.current_user(request)
        if user is None:  # visitors land on the public page; it links to the login
            return RedirectResponse("/about", 307)
        data, owners = views.overview(conn), accounts.owners(team)
        data["cases"] = views.owned(data["cases"], owners, owner, user["id"], "id")
        return page(request, "overview.html", data=data, owner=owner, flash=request.session.pop("flash", ""))

    def _case(conn, case_id: str) -> dict:
        try:
            return views.case_view(conn, case_id, clock())
        except KeyError:
            raise HTTPException(404) from None

    def _names(team) -> dict[str, str]:
        return {"api": "the API", **{p["id"]: p["name"] for p in accounts.people(team)}}

    @router.get("/cases/{case_id}", response_class=HTMLResponse, dependencies=signed_in)
    async def case(request: Request, case_id: str, conn=Depends(db), team=Depends(auth.team)):
        data = _case(conn, case_id)
        new_link = request.session.pop("new_link", None)
        return page(request, "case.html", v=data, rules=views.rule_tables(), new_link=new_link,
                    links=links.for_invoice(conn, data["invoice"].id), now=clock(),
                    names=_names(team), owner=accounts.owners(team).get(case_id), notes=accounts.notes(team, case_id),
                    colleagues=accounts.assignable(team), note_max=accounts.NOTE_MAX,
                    flash=request.session.pop("flash", ""))

    @router.get("/cases/{case_id}/panels", response_class=HTMLResponse, dependencies=signed_in)
    async def panels(request: Request, case_id: str, conn=Depends(db), team=Depends(auth.team)):
        return page(request, "_case_panels.html", v=_case(conn, case_id), rules=views.rule_tables(), now=clock(),
                    names=_names(team))

    @router.post("/cases/{case_id}/owner")
    async def set_owner(request: Request, case_id: str, owner: str = Form(""), csrf: str = Form(""), user=worker,
                        conn=Depends(db), team=Depends(auth.team)):
        auth.check_csrf(request, csrf)
        _case(conn, case_id)
        try:
            name = accounts.assign(team, case_id, owner, user, auth.can(user, "sensitive"), clock())
        except accounts.AccountError as error:
            request.session["flash"] = f"Not changed: {error}"
        else:
            accounts.log(team, user["id"], "assigned_case" if name else "released_case", clock(), case_id, name)
            request.session["flash"] = f"{name} now owns this case." if name else "This case has no owner now."
        return RedirectResponse(f"/cases/{case_id}", 303)

    @router.post("/cases/{case_id}/notes", dependencies=[Depends(auth.not_in_demo)])
    async def add_note(request: Request, case_id: str, body: str = Form(""), csrf: str = Form(""), user=worker,
                       conn=Depends(db), team=Depends(auth.team)):
        auth.check_csrf(request, csrf)
        _case(conn, case_id)
        try:
            accounts.add_note(team, case_id, user["id"], body, clock())
            accounts.log(team, user["id"], "added_note", clock(), case_id)
        except accounts.AccountError as error:
            request.session["flash"] = f"Not saved: {error}"
        return RedirectResponse(f"/cases/{case_id}#notes", 303)

    @router.post("/cases/{case_id}/link")
    async def make_link(request: Request, case_id: str, csrf: str = Form(""), user=worker, conn=Depends(db),
                        team=Depends(auth.team)):
        auth.check_csrf(request, csrf)
        data = _case(conn, case_id)
        token = links.create(conn, data["invoice"].id, clock())
        accounts.log(team, user["id"], "created_buyer_link", clock(), case_id)
        url = f"{links.base_url(request)}/b/{token}"
        who = supplier()
        _, intro = template("buyer_intro", {"invoice": data["invoice"].number, "buyer": data["customer"].canonical_name,
                                            "supplier": who["name"], "supplier_email": who["email"], "link": url})
        request.session["new_link"] = {"url": url, "intro": intro}  # shown once, never stored in clear
        return RedirectResponse(f"/cases/{case_id}#links", 303)

    @router.post("/cases/{case_id}/link/{digest}/revoke")
    async def revoke_link(request: Request, case_id: str, digest: str, csrf: str = Form(""), user=worker,
                          conn=Depends(db), team=Depends(auth.team)):
        auth.check_csrf(request, csrf)
        if links.revoke(conn, digest):
            accounts.log(team, user["id"], "revoked_buyer_link", clock(), case_id)
        return RedirectResponse(f"/cases/{case_id}#links", 303)

    @router.post("/cases/{case_id}/payment-link")
    async def payment_link(request: Request, case_id: str, csrf: str = Form(""), user=Depends(auth.require("sensitive")),
                           conn=Depends(db), team=Depends(auth.team)):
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
        accounts.log(team, user["id"], "created_payment_link", clock(), case_id, views.inr(amount))
        request.session["flash"] = f"Test-mode payment link created: {made['short_url']}"
        return RedirectResponse(f"/cases/{case_id}", 303)

    @router.get("/ops", response_class=HTMLResponse, dependencies=signed_in)
    async def ops(request: Request, owner: str = "", conn=Depends(db), team=Depends(auth.team)):
        cards = views.owned(views.open_cards(conn), accounts.owners(team), owner, auth.current_user(request)["id"],
                            "case_id")
        return page(request, "ops.html", cards=cards, owner=owner, flash=request.session.pop("flash", ""))

    @router.post("/ops/cards/{card_id}")
    async def decide(
        request: Request, card_id: str, decision: str = Form(...), note: str = Form("", max_length=1000),
        candidate: int | None = Form(None), accept_tds: bool = Form(False), email: str = Form(""),
        close_dispute: bool = Form(False), pause: bool = Form(False), csrf: str = Form(""),
        back: str = Form("/ops"), user=Depends(auth.require("routine")), conn=Depends(db), team=Depends(auth.team),
    ):
        auth.check_csrf(request, csrf)
        card = conn.execute("SELECT kind, case_id FROM cards WHERE id = ?", (card_id,)).fetchone()
        if card is None:
            raise HTTPException(404)
        if not auth.can(user, auth.card_permission(card["kind"], close_dispute)):
            raise auth.Denied("This decision needs a manager.")
        options = {k: v for k, v in {"candidate": candidate, "accept_tds": accept_tds, "email": email,
                                     "close_dispute": close_dispute, "pause": pause}.items() if v not in (None, "", False)}
        now = clock()
        try:
            service.decide_card(conn, card_id, decision, deps, now, note, decided_by=user["id"], options=options)
            accounts.log(team, user["id"], "decided_card", now, card["case_id"],
                         f"{card['kind'].replace('_', ' ')}: {service.DECISIONS[decision].replace('_', ' ')}")
            service.dispatch(conn, deps, now)
            request.session["flash"] = f"Recorded: {decision}. The case has been re-run."
        except KeyError:
            raise HTTPException(404) from None
        except service.DecisionError as error:
            request.session["flash"] = f"Not recorded: {error}"
        return RedirectResponse(local_path(back, "/ops"), 303)

    @router.get("/rules", response_class=HTMLResponse, dependencies=signed_in)
    async def rules(request: Request):
        return page(request, "rules.html", rules=views.rule_tables(), limits=deps.policy.limits, policy=deps.policy)

    @router.get("/events", response_class=HTMLResponse, dependencies=signed_in)
    async def event_log(request: Request, kind: str = "", case: str = "", conn=Depends(db)):
        rows = conn.execute(
            "SELECT * FROM events WHERE (?1 = '' OR kind = ?1) AND (?2 = '' OR case_id = ?2) ORDER BY rowid DESC "
            "LIMIT 500", (kind, case),
        ).fetchall()
        kinds = [r[0] for r in conn.execute("SELECT DISTINCT kind FROM events ORDER BY kind")]
        return page(request, "events.html", rows=rows, kinds=kinds, kind=kind, case=case,
                    payload=lambda p: json.dumps(json.loads(p), ensure_ascii=False)[:240])

    @router.get("/results", response_class=HTMLResponse, dependencies=signed_in)
    async def results(request: Request):
        return page(request, "results.html", report=views.results())

    return router
