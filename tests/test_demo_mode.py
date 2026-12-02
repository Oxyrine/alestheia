"""The public demo: open only when DEMO_MODE=1, and then unable to mail, take uploads or make payment links."""
import re

import pytest
from fastapi.testclient import TestClient

from dlra import demo
from dlra.db import connect
from dlra.web import app as web
from dlra.web import auth, routes_dashboard, views

PDF = b"%PDF-1.4 fake"


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "1")
    monkeypatch.delenv("MAIL_MODE", raising=False)
    monkeypatch.delenv("SUPPLIER_PASSWORD_HASH", raising=False)
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_abc")
    routes_dashboard.reset_limiter.hits.clear()
    db = str(tmp_path / "demo.db")
    app = web.create_app(db, mode="keyword", run_scheduler=False, clock=web.Clock(demo.NOW),
                         upload_dir=tmp_path / "up")
    return TestClient(app), db, tmp_path / "up"


def csrf_of(html: str) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def play_buyer(client, case_id="K-1089") -> str:
    token = csrf_of(client.get(f"/cases/{case_id}").text)
    response = client.post(f"/cases/{case_id}/buyer-demo", data={"csrf": token}, follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"].startswith("/b/")
    return response.headers["location"]


def test_about_leads_into_the_demo(site):
    client, _, _ = site
    page = client.get("/about").text
    assert 'href="/demo">Try the demo</a>' in page and 'href="/demo?next=/cases/K-1052"' in page
    assert "{{" not in page


@pytest.mark.parametrize("target, expected", [
    ("/", "/?tour=1"), ("/cases/K-1052", "/cases/K-1052"),
    ("//evil.example", "/?tour=1"), ("/\\evil.example", "/?tour=1"), ("https://evil.example", "/?tour=1"),
])
def test_demo_entry_logs_in_and_stays_on_this_site(site, target, expected):
    client, _, _ = site
    response = client.get("/demo", params={"next": target}, follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == expected
    assert "Shared public demo" in client.get("/ops").text


def test_a_demo_session_dies_when_the_demo_is_switched_off(site, monkeypatch):
    client, _, _ = site
    client.get("/demo")
    assert client.get("/ops", follow_redirects=False).status_code == 200
    monkeypatch.delenv("DEMO_MODE")
    assert client.get("/ops", follow_redirects=False).status_code == 303
    assert client.get("/demo").status_code == 404
    about = client.get("/about").text
    assert "Supplier log in" in about and 'href="/demo' not in about


def test_tour_offers_plain_words_or_business_terms(site):
    client, _, _ = site
    client.get("/demo")
    page = client.get("/").text
    assert 'data-tour-level="simple"' in page and 'data-tour-level="regular"' in page
    script = client.get("/static/app.js").text
    # every step must be written both ways
    assert script.count("      simple: ") == script.count("      regular: ") >= 10


def test_every_tour_target_exists(site):
    client, _, _ = site
    client.get("/demo")
    pages = [client.get(p).text for p in ("/", "/cases/K-1052", "/cases/K-1089", "/ops")]
    pages.append(client.get(play_buyer(client)).text)
    script = client.get("/static/app.js").text
    targets = set(re.findall(r'target: "([a-z-]+)"', script))
    assert targets and all(any(f'data-tour="{name}"' in page for page in pages) for name in targets), targets


def test_demo_makes_no_payment_link(site, monkeypatch):
    client, _, _ = site
    client.get("/demo")
    monkeypatch.setattr("dlra.integrations.razorpay.create_payment_link",
                        lambda *a, **k: pytest.fail("the demo must not call Razorpay"))
    token = csrf_of(client.get("/cases/K-882").text)
    page = client.post("/cases/K-882/payment-link", data={"csrf": token})
    assert "Payment links are off in the public demo" in page.text


def test_demo_buyer_can_report_a_payment_but_not_upload(site):
    client, db, uploads = site
    client.get("/demo")
    url = play_buyer(client)
    html = client.get(url).text
    assert "File uploads are off" in html and 'type="file"' not in html and 'href="/cases/K-1089"' in html
    form = {"csrf": csrf_of(html), "nonce": re.search(r'name="nonce" value="([^"]+)"', html).group(1),
            "amount": "1000", "paid_on": "2026-11-20", "utr": "DEMO000012345"}
    response = client.post(f"{url}/payment", data=form, files={"remittance": ("r.pdf", PDF)}, follow_redirects=False)
    assert response.status_code == 303 and not uploads.exists()
    assert connect(db).execute("SELECT COUNT(*) FROM evidence WHERE field = 'remittance_note' AND case_id = 'K-1089' "
                               "AND source_type = 'buyer_page'").fetchone()[0] == 0
    # the guide follows a demo visitor here
    assert 'id="tour"' in html and "/mascots.css" in html and 'data-tour="buyer-actions"' in html
    # someone holding only the link, with no demo session, gets no way into the dashboard, no mascot and no script
    stranger = TestClient(client.app).get(url).text
    for demo_only in ('href="/cases/', 'id="tour"', "mascot", "<script"):
        assert demo_only not in stranger, demo_only


def test_reset_rebuilds_the_demo_data(site):
    client, db, _ = site
    client.get("/demo")
    play_buyer(client)
    assert connect(db).execute("SELECT COUNT(*) FROM magic_links").fetchone()[0] == 1
    assert client.post("/demo/reset", data={"csrf": "wrong"}).status_code == 400
    page = client.post("/demo/reset", data={"csrf": csrf_of(client.get("/").text)})
    assert "back to its starting point" in page.text
    conn = connect(db)
    assert conn.execute("SELECT COUNT(*) FROM magic_links").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0] == 6


def test_reset_needs_a_session(site):
    client, _, _ = site
    assert client.post("/demo/reset", data={"csrf": "x"}, follow_redirects=False).status_code == 303


def test_demo_refuses_to_boot_with_real_mail(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "1")
    monkeypatch.setenv("MAIL_MODE", "smtp")
    with pytest.raises(ValueError, match="MAIL_MODE=log"):
        web.create_app(str(tmp_path / "x.db"), mode="keyword")


def test_without_demo_mode_the_demo_routes_do_not_exist(tmp_path, monkeypatch):
    monkeypatch.delenv("DEMO_MODE", raising=False)
    client = TestClient(web.create_app(str(tmp_path / "x.db"), mode="keyword", run_scheduler=False))
    assert client.get("/demo").status_code == 404
    assert client.post("/demo/reset").status_code == 404
    assert not auth.demo_mode()


@pytest.mark.parametrize("state, decisions, cards, expected", [
    (None, [], 0, (0, None, "agent")),
    ("DISPUTE", [], 0, (2, None, "agent")),
    ("DISPUTE", [{"allowed": 1, "rule_id": "S-DISPUTE-A1"}], 0, (4, "open", "agent")),
    ("DISPUTE", [{"allowed": 0, "rule_id": "H-04"}], 1, (4, "shut", "you")),
    ("DISPUTE", [{"allowed": 0, "rule_id": "C-HOURS"}], 0, (4, "open", "agent")),  # held for hours, not refused
])
def test_stage(state, decisions, cards, expected):
    got = views.stage(state, decisions, cards)
    assert (got["stop"], got["gate"], got["who"]) == expected


@pytest.mark.parametrize("path", ["/mascots.css", "/about.js", "/static/app.js", "/static/app.css"])
def test_new_assets_are_served_under_the_same_policy(site, path):
    client, _, _ = site
    response = client.get(path)
    assert response.status_code == 200 and "default-src 'self'" in response.headers["content-security-policy"]


def test_no_page_needs_an_inline_style_or_script(site):
    """The CSP has no 'unsafe-inline', so either one would silently do nothing in a browser."""
    client, _, _ = site
    client.get("/demo")
    url = play_buyer(client)
    for path in ["/about", "/", "/cases/K-1052", "/ops", "/rules", "/events", "/results", url]:
        html = client.get(path).text
        assert not re.search(r"\sstyle=|<style|\son\w+=|<script(?![^>]*\ssrc=)", html), path


def test_live_tools_are_capped_and_stay_off_the_cases(site, monkeypatch):
    from dlra.web import routes_tools as tools
    client, db, _ = site
    monkeypatch.setenv("CRUSTDATA_API_KEY", "k")
    monkeypatch.setenv("OLOSTEP_API_KEY", "k")
    monkeypatch.setitem(tools.day, "date", None)
    calls = []
    monkeypatch.setattr(tools.crustdata, "fetch", lambda d: calls.append(d) or {
        "basic_info": {"name": "Acme"}, "headcount": {"total": 10, "growth_percent": {"qoq": -4.25}}})
    monkeypatch.setattr(tools.olostep, "scrape", lambda u: calls.append(u) or "write to Sales@Acme.example")
    assert TestClient(client.app).get("/tools", follow_redirects=False).status_code == 303  # needs a session
    client.get("/demo")
    before = connect(db).execute("SELECT COUNT(*) FROM events").fetchone()[0]

    def post(path, **data):
        return client.post(path, data={"csrf": csrf_of(client.get("/tools").text), **data})

    assert "-4.2%" in post("/tools/crustdata", domain="https://www.Acme.com/").text and calls == ["acme.com"]
    assert "sales@acme.example" in post("/tools/olostep", url="https://acme.com/contact").text
    for bad in ("http://acme.com", "https://127.0.0.1/x", "https://localhost/x", "https://intranet.local/x"):
        assert "public https address" in post("/tools/olostep", url=bad).text
    assert "such as stripe.com" in post("/tools/crustdata", domain="not a domain").text
    assert len(calls) == 2  # refused inputs cost nothing
    for _ in range(3):
        post("/tools/crustdata", domain="acme.com")
    assert "5 live lookups" in post("/tools/crustdata", domain="acme.com").text and len(calls) == 5
    assert connect(db).execute("SELECT COUNT(*) FROM events").fetchone()[0] == before  # no case changes
