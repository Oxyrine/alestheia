"""Dashboard, buyer page and Razorpay webhook, through HTTP."""
import hashlib
import hmac
import json
import re
from contextlib import closing
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from dlra import demo
from dlra.db import connect
from dlra.web import app as web
from dlra.web import auth, links, routes_buyer

PASSWORD = "correct horse battery"
EMAIL = "accounts@shakti-industrial.example"  # the default ADMIN_EMAIL
SECRET = "whsec_test"


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("web")
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("SUPPLIER_PASSWORD_HASH", auth.hash_password(PASSWORD))
        mp.setenv("OPS_TOKEN", "ops")
        mp.setenv("RAZORPAY_WEBHOOK_SECRET", SECRET)
        mp.setenv("RAZORPAY_KEY_ID", "rzp_test_abc")
        clock = web.Clock(demo.NOW)
        app = web.create_app(str(tmp / "t.db"), mode="keyword", run_scheduler=False, clock=clock, upload_dir=tmp)
        yield TestClient(app), str(tmp / "t.db"), tmp


def csrf_of(html: str) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


@pytest.fixture
def supplier(server):
    client, _, _ = server
    client.cookies.clear()
    auth.login_limiter.hits.clear()
    auth.address_limiter.hits.clear()  # each test logs in afresh; the limiter itself is tested below
    page = client.get("/login")
    response = client.post("/login", data={"email": EMAIL, "password": PASSWORD, "next": "/", "csrf": csrf_of(page.text)},
                           follow_redirects=False)
    assert response.status_code == 303
    return client


def test_dashboard_needs_a_login(server):
    client, _, _ = server
    client.cookies.clear()
    assert client.get("/", follow_redirects=False).headers["location"] == "/about"
    for path in ("/cases/K-1060", "/ops", "/rules", "/events", "/results"):
        response = client.get(path, follow_redirects=False)
        assert response.status_code == 303 and response.headers["location"].startswith("/login"), path


def test_wrong_password_and_missing_csrf(server):
    client, _, _ = server
    client.cookies.clear()
    page = client.get("/login")
    assert "do not match" in client.post(
        "/login", data={"email": EMAIL, "password": "nope", "csrf": csrf_of(page.text)}).text
    assert client.post("/login", data={"email": EMAIL, "password": PASSWORD, "csrf": "forged"}).status_code == 400


def test_login_is_rate_limited(server):
    client, _, _ = server
    client.cookies.clear()
    auth.login_limiter.hits.clear()
    page = client.get("/login")
    texts = [client.post("/login", data={"email": EMAIL, "password": "nope", "csrf": csrf_of(page.text)}).text for _ in range(6)]
    assert "Too many attempts" in texts[-1] and "Too many attempts" not in texts[0]
    auth.login_limiter.hits.clear()


def test_case_view_shows_refusals_with_their_cards_and_the_rule_panel(supplier):
    html = supplier.get("/cases/K-1060").text
    assert "Refused: mark paid." in html and "Ambiguous allocation card raised" in html
    assert 'class="rule-state current"' in html and "firing" in html
    for label in ("Cash received", "TDS reported by buyer", "TDS evidenced", "Unexplained", "Status"):
        assert label in html
    assert "₹7,670" in html and "TEST MODE" in html
    overview = supplier.get("/").text
    assert "referred" in overview and "not used for decisions" in overview


def make_link(supplier, case_id="K-1041") -> str:
    page = supplier.get(f"/cases/{case_id}")
    html = supplier.post(f"/cases/{case_id}/link", data={"csrf": csrf_of(page.text)}).text
    return re.search(r'value="https?://[^"/]+(/b/[^"]+)"', html).group(1)


def buyer_form(client, url):
    html = client.get(url).text
    return csrf_of(html), re.search(r'name="nonce" value="([^"]+)"', html).group(1), html


def test_buyer_page_shows_no_limits_and_counts_a_duplicate_once(server, supplier):
    _, db, _ = server
    url = make_link(supplier)
    buyer = TestClient(supplier.app)
    csrf, nonce, html = buyer_form(buyer, url)
    assert "This page was sent by Shakti Industrial Supplies" in html and "Awaiting supplier response" in html
    for secret in ("60 days", "25%", "late_fee_waiver", "max_instalments", "Konkan"):
        assert secret not in html
    form = {"csrf": csrf, "nonce": nonce, "reason": "quantity", "text": "Two drums short"}
    assert buyer.post(f"{url}/dispute", data=form, follow_redirects=False).status_code == 303
    assert buyer.post(f"{url}/dispute", data=form, follow_redirects=False).status_code == 303
    conn = connect(db)
    events = conn.execute("SELECT COUNT(*) FROM events WHERE kind = 'buyer_submission' AND dedup_key = ?",
                          (f"buyer:{nonce}",)).fetchone()[0]
    assert events == 1
    assert "Dispute under review" in buyer.get(url).text


@pytest.mark.parametrize("form, data, error", [
    ("payment", {"amount": "1000", "paid_on": "2026-11-20", "utr": "short"}, "A UTR is 12 to 22"),
    ("payment", {"amount": "-5", "paid_on": "2026-11-20", "utr": "HDFC0000123456"}, "above zero"),
    ("dispute", {"reason": "quality", "text": ""}, "Describe the problem"),
    ("document", {"document": "passport"}, "Choose a document"),
])
def test_buyer_form_errors_render_inline(server, supplier, form, data, error):
    url = make_link(supplier, "K-1089")
    buyer = TestClient(supplier.app)
    csrf, nonce, _ = buyer_form(buyer, url)
    response = buyer.post(f"{url}/{form}", data={"csrf": csrf, "nonce": nonce, **data})
    assert response.status_code == 422 and error in response.text


def test_all_five_buyer_actions_submit(server, supplier):
    url = make_link(supplier, "K-1089")
    buyer = TestClient(supplier.app)
    forms = [
        ("acknowledge", {}),
        ("document", {"document": "po_copy", "note": "Please resend"}),
        ("date", {"amount": "1000", "dates": "2026-12-10"}),
        ("payment", {"amount": "240000", "paid_on": "2026-11-26", "utr": "HDFCN5202611260001", "tds": ""}),
        ("dispute", {"reason": "price", "text": "Rate differs from the order"}),
    ]
    for form, data in forms:
        csrf, nonce, _ = buyer_form(buyer, url)
        response = buyer.post(f"{url}/{form}", data={"csrf": csrf, "nonce": nonce, **data}, follow_redirects=False)
        assert response.status_code == 303, (form, response.text[:300])


def test_upload_must_be_a_real_pdf_or_image(server, supplier):
    url = make_link(supplier, "K-1052")
    buyer = TestClient(supplier.app)
    csrf, nonce, _ = buyer_form(buyer, url)
    data = {"csrf": csrf, "nonce": nonce, "amount": "86400", "paid_on": "2026-11-26", "utr": "HDFCN5202611260002"}
    bad = buyer.post(f"{url}/payment", data=data, files={"remittance": ("x.pdf", b"MZ not a pdf", "application/pdf")})
    assert bad.status_code == 422 and "Upload a PDF" in bad.text
    good = buyer.post(f"{url}/payment", data=data, files={"remittance": ("x.pdf", b"%PDF-1.4 ok", "application/pdf")},
                      follow_redirects=False)
    assert good.status_code == 303


def test_unknown_expired_and_revoked_links_all_404(server, supplier):
    _, db, _ = server
    conn = connect(db)
    old = links.create(conn, "INV-1041", demo.NOW - timedelta(days=31))
    live = links.create(conn, "INV-1041", demo.NOW)
    links.revoke(conn, links.digest(live))
    buyer = TestClient(supplier.app)
    for token in ("nope", old, live):
        assert buyer.get(f"/b/{token}").status_code == 404


def test_documents_are_scoped_to_the_link(server, supplier):
    _, db, _ = server
    url = make_link(supplier, "K-1041")
    buyer = TestClient(supplier.app)
    html = buyer.get(url).text
    own = re.findall(r'href="(/b/[^"]+/doc/[^"]+)"', html)
    assert own and all(buyer.get(d).status_code == 200 for d in own)
    other = connect(db).execute("SELECT id FROM evidence WHERE case_id = 'K-1052' AND field = 'invoice_document'")
    assert buyer.get(f"{url}/doc/{other.fetchone()['id']}").status_code == 404


def test_buyer_rate_limit(server, supplier):
    url = make_link(supplier, "K-1077")
    buyer = TestClient(supplier.app)
    routes_buyer.limiter.hits.clear()
    codes = []
    for _ in range(11):
        csrf, nonce, _ = buyer_form(buyer, url)
        codes.append(buyer.post(f"{url}/acknowledge", data={"csrf": csrf, "nonce": nonce},
                                follow_redirects=False).status_code)
    assert codes[:10] == [303] * 10 and codes[10] == 429


def test_ops_decision_is_an_event_and_reruns_the_case(server, supplier):
    _, db, _ = server
    conn = connect(db)
    card = conn.execute("SELECT id FROM cards WHERE case_id = 'K-1077' AND kind = 'low_conf_contact'").fetchone()
    runs = conn.execute("SELECT COUNT(*) FROM runs WHERE case_id = 'K-1077'").fetchone()[0]
    page = supplier.get("/ops")
    response = supplier.post(f"/ops/cards/{card['id']}", data={
        "csrf": csrf_of(page.text), "decision": "approve", "email": "accounts@godhuli-elec.example"},
        follow_redirects=False)
    assert response.status_code == 303
    assert conn.execute("SELECT 1 FROM events WHERE kind = 'human_decision' AND case_id = 'K-1077'").fetchone()
    assert conn.execute("SELECT COUNT(*) FROM runs WHERE case_id = 'K-1077'").fetchone()[0] > runs


def signed(body: dict) -> tuple[bytes, str]:
    raw = json.dumps(body).encode()
    return raw, hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()


def test_razorpay_webhook_signature_and_dedup(server):
    client, db, _ = server
    event = {"event": "payment_link.paid", "payload": {
        "payment_link": {"entity": {"notes": {"invoice_number": "INV-1089"}}},
        "payment": {"entity": {"id": "pay_T1", "amount": 1000000, "created_at": 1795000000}}}}
    raw, sig = signed(event)
    headers = {"X-Razorpay-Signature": sig, "X-Razorpay-Event-Id": "evt_1", "Content-Type": "application/json"}
    assert client.post("/webhooks/razorpay", content=raw, headers={**headers, "X-Razorpay-Signature": "bad"}
                       ).status_code == 400
    assert client.post("/webhooks/razorpay", content=raw, headers=headers).json()["duplicate"] is False
    assert client.post("/webhooks/razorpay", content=raw, headers=headers).json()["duplicate"] is True

    # Razorpay also reports the same payment as payment.captured, under a different event id.
    raw, sig = signed({**event, "event": "payment.captured"})
    second = client.post("/webhooks/razorpay", content=raw,
                         headers={**headers, "X-Razorpay-Signature": sig, "X-Razorpay-Event-Id": "evt_2"})
    assert second.status_code == 200 and second.json()["duplicate"] is True
    assert connect(db).execute("SELECT COUNT(*) FROM payments WHERE id = 'RZP-pay_T1'").fetchone()[0] == 1
    assert connect(db).execute("SELECT COUNT(*) FROM events WHERE dedup_key = 'rzp:evt_2'").fetchone()[0] == 0


def test_security_headers_and_robots(server):
    client, _, _ = server
    response = client.get("/login")
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert "default-src 'self'" in response.headers["Content-Security-Policy"]
    assert "Disallow: /b/" in client.get("/robots.txt").text


def test_badge_and_healthz_say_what_the_model_is_doing(supplier, server):
    client, _, _ = server
    assert "AI off: keyword rules" in supplier.get("/").text
    assert client.get("/healthz").json()["model"] == "off"


def test_boot_keeps_an_existing_database_and_rebuilds_an_outdated_one(tmp_path, monkeypatch):
    path = str(tmp_path / "keep.db")
    monkeypatch.delenv("RESET_ON_BOOT", raising=False)
    web.create_app(path, mode="keyword", run_scheduler=False)
    with closing(connect(path)) as conn:
        conn.execute("INSERT INTO cards (id, case_id, kind, reason) VALUES ('C-keep', 'K-882', 'note', 'kept')")
    web.create_app(path, mode="keyword", run_scheduler=False)
    with closing(connect(path)) as conn:
        assert conn.execute("SELECT 1 FROM cards WHERE id = 'C-keep'").fetchone()
        conn.execute("PRAGMA user_version = 1")
    web.create_app(path, mode="keyword", run_scheduler=False)
    with closing(connect(path)) as conn:
        assert not conn.execute("SELECT 1 FROM cards WHERE id = 'C-keep'").fetchone()
    monkeypatch.setenv("RESET_ON_BOOT", "1")
    assert web.needs_seed(path)
