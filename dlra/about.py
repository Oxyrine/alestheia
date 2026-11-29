"""The public pages: /about, its assets, robots.txt and the 404 page.

Nothing here reads the database. The rule table is rendered from rules.py so the page cannot drift.
The web app uses them with `about.install(app)`.
"""
import os
from html import escape
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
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


def _rules(rules) -> str:
    return "".join(f"<li>{escape(r.text)} <code>{r.id}</code></li>" for r in rules.values())


def _rule_rows() -> str:
    return "".join(
        f'<tr id="rule-{state}"><th scope="row">{escape(row.label)}</th>'
        f'<td class="allowed" data-label="Allowed"><ul>{_rules(row.allowed)}</ul></td>'
        f'<td class="refused" data-label="Forbidden"><ul>{_rules(row.forbidden)}</ul></td></tr>'
        for state, row in RULE_TABLE.items()
    )


def _video() -> str:
    url = os.environ.get("ABOUT_VIDEO_URL", "")
    if not url.startswith("https://"):
        return ""
    return (
        '<section aria-labelledby="video-title"><h2 id="video-title">Demo video</h2>'
        f'<iframe src="{escape(url)}" title="Demo video" loading="lazy" allowfullscreen></iframe></section>'
    )


def render(base_url: str) -> str:
    page = (ASSETS / "about.html").read_text(encoding="utf-8")
    for key, value in {
        "base": escape(base_url.rstrip("/")),
        "rule_rows": _rule_rows(),
        "h02": escape(rule_text("H-02")),
        "video": _video(),
    }.items():
        page = page.replace("{{" + key + "}}", value)
    return page


def install(app: FastAPI) -> None:
    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.update(HEADERS)
        return response

    @app.get("/about", response_class=HTMLResponse)
    async def about(request: Request):
        # BASE_URL is set in production: behind a proxy the request's own URL says http
        return render(os.environ.get("BASE_URL") or os.environ.get("RENDER_EXTERNAL_URL") or str(request.base_url))

    for name in ("about.css", "og.png", "favicon.svg"):
        app.add_api_route(f"/{name}", lambda name=name: FileResponse(ASSETS / name), methods=["GET"])

    @app.get("/robots.txt", response_class=PlainTextResponse)
    async def robots():
        return "User-agent: *\nAllow: /about\nDisallow: /api/\nDisallow: /b/\nDisallow: /cases/\nDisallow: /ops\n"

    @app.exception_handler(HTTPException)
    async def not_found(request: Request, error: HTTPException):
        if error.status_code != 404 or request.url.path.startswith("/api/"):
            return await http_exception_handler(request, error)
        return HTMLResponse((ASSETS / "404.html").read_text(encoding="utf-8"), 404)
