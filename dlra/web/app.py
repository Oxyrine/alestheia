"""The web service: supplier dashboard, buyer page, Razorpay webhook, the JSON API and the public pages.

    uv run uvicorn dlra.web.app:create_app --factory --reload

The SQLite file is kept across restarts. It is built from data/demo/ (all data is synthetic) when it is missing, when
it was made by an older schema, or when RESET_ON_BOOT=1. DLRA_MODE picks the pipeline:
  llm      the agent: model extraction, diagnosis and drafting, checked by code
  keyword  no model at all: keyword extraction, rule signals only, template drafts
  auto     llm when a provider key is set or LLM_OFFLINE=1 with a cache, else keyword (the default)
The mode is shown on every page.
"""
import os
import secrets
import tempfile
from contextlib import asynccontextmanager, closing
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from dlra import about, api, demo, events, llm, mailer, scheduler, service
from dlra.db import SCHEMA_VERSION, connect, schema_version
from dlra.draft import supplier
from dlra.integrations import razorpay
from dlra.policy import load_policy
from dlra.web import accounts, auth, routes_buyer, routes_dashboard, routes_people, routes_tools, views

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
IST = ZoneInfo("Asia/Kolkata")
MODES = {"llm": "Model extraction and drafting, checked by code", "keyword": "No model: keyword rules only"}
MODEL_TITLES = {
    "live": "Gemini first, Groq as the fallback, both on free tiers. If they run out, the site keeps working on its rules.",
    "exhausted": "Today's free model budget is spent, so new input is read by the keyword rules until it resets.",
    "replay": "No model provider is reachable from this server. Inputs it has seen before use the model answers saved "
              "in cache/llm/; anything new is read by the keyword rules.",
    "off": "No model: keyword extraction, rule signals and template drafts.",
}


def pick_mode(requested: str | None = None) -> str:
    mode = (requested or os.environ.get("DLRA_MODE") or "auto").lower()
    if mode in MODES:
        return mode
    offline_cache = os.environ.get("LLM_OFFLINE") == "1" and any(llm.DEFAULT_CACHE.glob("*.json"))
    return "llm" if llm.available() or offline_cache else "keyword"


class Clock:
    """Demo time while the boot replay runs, then real time."""

    def __init__(self, fixed: datetime | None = None):
        self.fixed = fixed

    def __call__(self) -> datetime:
        return self.fixed or datetime.now(IST)


def seed_demo(db_path: str, policy, mode: str) -> None:
    """Rebuild the demo data. Built aside, then copied over the live file with SQLite's backup API, so a reset works
    while other connections are open. Boot and reset never mail: demo.run() hands messages to a list."""
    with tempfile.TemporaryDirectory() as tmp, closing(connect(str(Path(tmp) / "seed.db"))) as fresh:
        demo.run(fresh, demo.make_deps(policy, lambda: demo.NOW, mode), mode, say=lambda *_: None)
        with closing(connect(db_path)) as live:
            fresh.backup(live)


def needs_seed(db_path: str) -> bool:
    """Build the demo data only when there is nothing usable to keep."""
    return os.environ.get("RESET_ON_BOOT") == "1" or schema_version(db_path) != SCHEMA_VERSION


def create_app(
    db_path: str | None = None, *, mode: str | None = None, seed: bool = True, run_scheduler: bool = True,
    clock: Clock | None = None, docs_dir: Path | None = None, upload_dir: Path | None = None,
) -> FastAPI:
    db_path = db_path or os.environ.get("DB_PATH", "demo.db")
    if Path(db_path).suffix != ".db":
        raise ValueError("DB_PATH must end in .db: it may be deleted and rebuilt at boot")
    if auth.demo_mode() and os.environ.get("MAIL_MODE", "log") != "log":
        raise ValueError("DEMO_MODE=1 needs MAIL_MODE=log: a public demo must never send mail")
    mode = pick_mode(mode)
    clock = clock or Clock()
    policy = load_policy()
    deps = demo.make_deps(policy, clock, mode)
    docs_dir = docs_dir or ROOT / "data" / "demo" / "pdfs"
    upload_dir = upload_dir or Path(os.environ.get("UPLOAD_DIR", ROOT / "uploads"))

    if seed and needs_seed(db_path):
        Path(db_path).unlink(missing_ok=True)
        seed_demo(db_path, policy, mode)

    staff_accounts, demo_accounts = accounts.staff_path(db_path), accounts.demo_path(db_path)
    if auth.configured_hash():
        with accounts.opened(staff_accounts) as conn:
            accounts.create_first_admin(conn, "Admin", os.environ.get("ADMIN_EMAIL") or supplier()["email"],
                                        auth.configured_hash(), clock())
    if auth.demo_mode():
        accounts.seed_demo(demo_accounts, clock())

    def reset_demo() -> None:
        seed_demo(db_path, policy, mode)
        accounts.seed_demo(demo_accounts, clock())

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        jobs = scheduler.start(db_path, deps, mailer.send) if run_scheduler else None
        yield
        if jobs:
            jobs.shutdown(wait=False)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
                  title="Diagnosis-Locked Receivables Agent")
    app.state.staff_accounts, app.state.demo_accounts = staff_accounts, demo_accounts
    production = bool(os.environ.get("RENDER") or os.environ.get("BASE_URL", "").startswith("https://"))
    app.add_middleware(SessionMiddleware, secret_key=os.environ.get("SESSION_SECRET") or secrets.token_urlsafe(32),
                       session_cookie="dlra_session", same_site="lax", https_only=production, max_age=8 * 3600)

    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.filters.update(inr=views.inr, ist=views.ist, rule_text=views.safe_rule_text)
    templates.env.globals.update(test_mode=razorpay.test_mode, model_state=lambda: llm.model_state(mode),
                                 model_badges=llm.MODEL_BADGES, model_titles=MODEL_TITLES, mode=mode, mode_label=MODES[mode],
                                 demo_mode=auth.demo_mode, mascot=about.mascot, wordmark=about.wordmark,
                                 current_user=auth.current_user, can=auth.can, card_permission=auth.card_permission)

    async def db():  # async so the connection is made on the handler's thread
        conn = connect(db_path)
        try:
            yield conn
        finally:
            conn.close()

    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    app.include_router(api.build_router(db_path, deps, clock=clock))
    app.include_router(routes_dashboard.build(templates, db, deps, clock, reset=reset_demo))
    app.include_router(routes_people.build(templates, clock))
    app.include_router(routes_buyer.build(templates, db, deps, clock, docs_dir, upload_dir))
    app.include_router(routes_tools.build(templates))

    @app.post("/webhooks/razorpay")
    async def razorpay_webhook(request: Request, x_razorpay_signature: str = Header(""),
                               x_razorpay_event_id: str = Header("")):
        body = await request.body()
        secret = os.environ.get("RAZORPAY_WEBHOOK_SECRET", "")
        if not secret:
            raise HTTPException(503, "webhook not configured")
        if not razorpay.verify_signature(body, x_razorpay_signature, secret):
            raise HTTPException(400, "bad signature")
        try:
            event = razorpay.parse(body)
            payment = razorpay.payment_from_event(event)
        except ValueError:
            raise HTTPException(400, "malformed event") from None
        if payment is None:
            return {"ok": True, "ignored": event.get("event")}
        event_id = x_razorpay_event_id or str(event.get("id") or payment.id)
        conn = connect(db_path)
        try:
            stored = service.record_payment(conn, payment, events.razorpay_key(event_id), kind="payment_received")
            if stored is not None:
                service.dispatch(conn, deps, clock())
        finally:
            conn.close()
        return {"ok": True, "duplicate": stored is None}

    @app.exception_handler(auth.Denied)
    async def denied(request: Request, error: auth.Denied):
        return templates.TemplateResponse(request, "denied.html", {"csrf": auth.csrf_token(request),
                                                                   "message": str(error)}, status_code=403)

    @app.get("/healthz")
    async def healthz():
        return {"ok": True, "data": "synthetic", "mode": mode, "model": llm.model_state(mode)}

    about.install(app, lambda: llm.model_state(mode))  # security headers (CSP default-src 'self': every script and style here is a file)
    return app
