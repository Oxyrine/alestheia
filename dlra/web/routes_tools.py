"""Live Crustdata and Olostep lookups, so a visitor can try the sponsor tools themselves.

Nothing here touches a case: a result is shown and forgotten, and a signal could only ever raise a review card (H-05).
Every call spends the owner's credits, so each visitor gets PER_VISITOR calls and the site PER_DAY.
"""
import ipaddress
import os
import re
from datetime import UTC, datetime
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, Form, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse

from dlra.integrations import crustdata, olostep
from dlra.web import auth

PER_VISITOR = 5
PER_DAY = 150
DOMAIN = re.compile(r"^(?=.{4,253}$)([a-z0-9-]{1,63}\.)+[a-z]{2,24}$")
day = {"date": None, "used": 0}  # ponytail: in memory, resets on restart; move to the database if it must survive one


def charge(request: Request) -> str:
    """Spend one lookup, or say why not. An empty string means it is allowed."""
    today = datetime.now(UTC).date()
    if day["date"] != today:
        day.update(date=today, used=0)
    if request.session.get("lookups", 0) >= PER_VISITOR:
        return f"You have used your {PER_VISITOR} live lookups for this visit."
    if day["used"] >= PER_DAY:
        return "The live lookups for today are used up. The saved examples on the case pages still work."
    day["used"] += 1
    request.session["lookups"] = request.session.get("lookups", 0) + 1
    return ""


def public_https(url: str) -> bool:
    parts = urlsplit(url.strip())
    host = parts.hostname or ""
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        pass
    return (parts.scheme == "https" and "." in host and not host.endswith((".local", ".internal", ".localhost"))
            and len(url) <= 300)


def failure(tool: str, error: Exception) -> str:
    if isinstance(error, RuntimeError):
        return f"{tool} is not set up on this site."
    if isinstance(error, httpx.HTTPStatusError):
        status = error.response.status_code
        return {400: f"{tool} did not accept that input.", 429: f"{tool} is busy. Try again in a minute."}.get(
            status, f"{tool} could not answer (status {status}).")
    return f"{tool} could not be reached."


def build(templates) -> APIRouter:
    router = APIRouter(dependencies=[Depends(auth.require())])
    may_look_up = [Depends(auth.require("work"))]  # a lookup spends the owner's credits

    def page(request: Request, **context) -> HTMLResponse:
        left = max(PER_VISITOR - request.session.get("lookups", 0), 0)
        return templates.TemplateResponse(request, "tools.html", {
            "csrf": auth.csrf_token(request), "left": left, "per_visitor": PER_VISITOR,
            "crust_on": bool(os.environ.get("CRUSTDATA_API_KEY")),
            "olo_on": bool(os.environ.get("OLOSTEP_API_KEY")), **context})

    @router.get("/tools", response_class=HTMLResponse)
    async def tools(request: Request):
        return page(request)

    @router.post("/tools/crustdata", response_class=HTMLResponse, dependencies=may_look_up)
    async def company(request: Request, domain: str = Form(""), csrf: str = Form("")):
        auth.check_csrf(request, csrf)
        domain = domain.strip().casefold()
        for prefix in ("https://", "http://", "www."):
            domain = domain.removeprefix(prefix)
        domain = domain.strip("/")
        if not DOMAIN.match(domain):
            return page(request, crust_error="Enter a company domain such as stripe.com.", crust_domain=domain[:253])
        if (why := charge(request)):
            return page(request, crust_error=why, crust_domain=domain)
        try:
            data = await run_in_threadpool(crustdata.fetch, domain)
        except (RuntimeError, httpx.HTTPError) as error:
            return page(request, crust_error=failure("Crustdata", error), crust_domain=domain)
        head = data.get("headcount") or {}
        return page(request, crust_domain=domain, crust_found=bool(data), crust={
            "name": (data.get("basic_info") or {}).get("name"), "total": head.get("total"),
            "growth": head.get("growth_percent") or {}})

    @router.post("/tools/olostep", response_class=HTMLResponse, dependencies=may_look_up)
    async def scrape(request: Request, url: str = Form(""), csrf: str = Form("")):
        auth.check_csrf(request, csrf)
        url = url.strip()
        if not public_https(url):
            return page(request, olo_error="Enter a public https address, such as a company's contact page.",
                        olo_url=url[:300])
        if (why := charge(request)):
            return page(request, olo_error=why, olo_url=url)
        try:
            text = await run_in_threadpool(olostep.scrape, url)
        except (RuntimeError, httpx.HTTPError) as error:
            return page(request, olo_error=failure("Olostep", error), olo_url=url)
        return page(request, olo_url=url, olo_done=True, olo_emails=olostep.to_fixture("", url, text)["emails"][:20])

    return router
