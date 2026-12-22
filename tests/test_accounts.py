"""Staff accounts: who may do what, joining and leaving, and the wall between the public demo and the office."""
import re
from contextlib import closing
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from dlra import demo
from dlra.db import connect, new_id
from dlra.web import accounts, auth, links
from dlra.web import app as web

PASSWORD = "correct horse battery"
ADMIN = "owner@office.example"
ROLES = ("viewer", "accountant", "manager", "admin")


class Office:
    def __init__(self, app, db):
        self.app, self.db, self.staff_db = app, db, app.state.staff_accounts

    def client(self) -> TestClient:
        return TestClient(self.app)

    def login(self, email: str, password: str = PASSWORD) -> TestClient:
        client = self.client()
        response = post(client, "/login", "/login", email=email, password=password)
        assert response.status_code == 303, response.text[-600:]
        return client

    def staff(self):
        return closing(accounts.connect(self.staff_db))

    def person(self, role: str) -> tuple[TestClient, str]:
        """A new person who joined through the invite link, signed in."""
        email = f"{new_id(role)}@office.example"
        with self.staff() as conn:
            token = accounts.invite(conn, f"Some {role.title()}", email, role, demo.NOW)
            user_id = accounts.by_email(conn, email)["id"]
        client = self.client()
        assert post(client, f"/invite/{token}", f"/invite/{token}", password=PASSWORD).headers["location"] == "/"
        return client, user_id

    def card(self, kind: str, case_id: str = "K-882") -> str:
        card_id = new_id("C")
        with closing(connect(self.db)) as conn:
            conn.execute("INSERT INTO cards (id, case_id, kind, reason) VALUES (?, ?, ?, 'test')", (card_id, case_id, kind))
        return card_id

    def card_row(self, card_id: str):
        with closing(connect(self.db)) as conn:
            return conn.execute("SELECT * FROM cards WHERE id = ?", (card_id,)).fetchone()


def csrf_of(html: str) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def post(client, page: str, path: str, **data):
    return client.post(path, data={"csrf": csrf_of(client.get(page).text), **data}, follow_redirects=False)


@pytest.fixture(scope="module")
def office(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("office")
    with pytest.MonkeyPatch.context() as mp:
        for name in ("ACCOUNTS_DB_PATH", "BASE_URL", "RENDER"):
            mp.delenv(name, raising=False)
        mp.setenv("DEMO_MODE", "1")  # the hardest case: the office and the public demo on one site
        mp.delenv("MAIL_MODE", raising=False)
        mp.setenv("SUPPLIER_PASSWORD_HASH", auth.hash_password(PASSWORD))
        mp.setenv("ADMIN_EMAIL", ADMIN)
        db = str(tmp / "t.db")
        app = web.create_app(db, mode="keyword", run_scheduler=False, clock=web.Clock(demo.NOW), upload_dir=tmp)
        yield Office(app, db)


@pytest.fixture(autouse=True)
def fresh_limits():
    auth.login_limiter.hits.clear()
    auth.address_limiter.hits.clear()


# --- roles --------------------------------------------------------------------

READ = ["/", "/cases/K-1060", "/cases/K-1060/panels", "/ops", "/rules", "/events", "/results", "/tools", "/account"]
LEAST = {  # the least role that may use each write or admin route
    "/people": "admin", "/activity": "admin", "/people/{user_id}/{action}": "admin",
    "/cases/{case_id}/payment-link": "manager",
    "/cases/{case_id}/owner": "accountant", "/cases/{case_id}/notes": "accountant",
    "/cases/{case_id}/link": "accountant", "/cases/{case_id}/link/{digest}/revoke": "accountant",
    "/cases/{case_id}/buyer-demo": "accountant", "/ops/cards/{card_id}": "accountant",
    "/tools/crustdata": "accountant", "/tools/olostep": "accountant",
    "/account/name": "viewer", "/account/password": "viewer",
}
# no role involved: signed out, a public form, or its own test below
OTHER = {"/login", "/logout", "/invite/{token}", "/webhooks/razorpay", "/demo/reset", "/demo/role"}


def routes(router):
    for route in router.routes:
        if isinstance(route, APIRoute):
            yield route
        elif hasattr(route, "original_router"):  # newer FastAPI keeps an included router whole
            yield from routes(route.original_router)


@pytest.mark.parametrize("role", ROLES)
def test_each_role_reaches_what_it_should_and_nothing_else(office, role):
    client, _ = office.person(role)
    for path in READ:
        assert client.get(path).status_code == 200, path
    for path, least in LEAST.items():
        url = path.format(user_id="U-none", action="role", case_id="K-1060", digest="none", card_id="C-none") \
            if "{" in path else path
        allowed = ROLES.index(role) >= ROLES.index(least)
        # a forged form token: a permitted role gets as far as the token check (400), any other is stopped first (403)
        response = client.get(url) if path == "/activity" else client.post(url, data={"csrf": "x", "decision": "approve"})
        assert (response.status_code != 403) == allowed, (path, response.status_code)
        assert allowed or "Your role does not allow this" in response.text
        stranger = office.client()
        response = (stranger.get if path == "/activity" else stranger.post)(
            url, **({} if path == "/activity" else {"data": {"decision": "approve"}}), follow_redirects=False)
        assert response.status_code == 303 and response.headers["location"].startswith("/login"), path


def test_every_writing_route_is_in_the_table_above(office):
    writing = {r.path for r in routes(office.app.router) if "POST" in r.methods
               and not r.path.startswith(("/api", "/b/", "/{token}", "/cards"))}
    assert "/ops/cards/{card_id}" in writing
    assert writing <= set(LEAST) | OTHER, writing - set(LEAST) - OTHER


@pytest.mark.parametrize("kind", ["low_conf_contact", "out_of_policy_request", "material_correction", "formal_notice_draft",
                                  "distress_review", "a_kind_added_later"])
def test_sensitive_and_unknown_cards_need_a_manager(office, kind):
    card = office.card(kind)
    accountant, _ = office.person("accountant")
    assert "Needs a manager" in accountant.get("/ops").text
    for decision in ("approve", "reject", "changes"):
        assert post(accountant, "/ops", f"/ops/cards/{card}", decision=decision).status_code == 403
    assert office.card_row(card)["status"] == "open"
    manager, _ = office.person("manager")
    assert post(manager, "/ops", f"/ops/cards/{card}", decision="reject").status_code == 303
    assert office.card_row(card)["status"] == "rejected"


def test_an_accountant_works_a_dispute_but_cannot_close_it(office):
    card = office.card("dispute_dossier")
    accountant, user_id = office.person("accountant")
    assert post(accountant, "/ops", f"/ops/cards/{card}", decision="approve", close_dispute="true").status_code == 403
    assert office.card_row(card)["status"] == "open"
    assert post(accountant, "/ops", f"/ops/cards/{card}", decision="approve", note="Sent photos").status_code == 303
    row = office.card_row(card)
    assert row["status"] == "approved" and row["decided_by"] == user_id
    page = accountant.get("/cases/K-882").text
    assert "Decided by Some Accountant" in page and "Sent photos" in page
    admin = office.login(ADMIN)
    assert "dispute dossier: approved" in admin.get("/activity", params={"person": user_id}).text


# --- joining, leaving, passwords ----------------------------------------------


def test_admin_adds_a_person_and_the_link_works_once(office):
    admin = office.login(ADMIN)
    assert post(admin, "/people", "/people", name="Asha", email="asha@office.example", role="accountant").status_code == 303
    page = admin.get("/people").text
    link = re.search(r'value="https?://[^/]+(/invite/[^"]+)"', page).group(1)
    assert "/invite/" not in admin.get("/people").text  # shown once
    with office.staff() as conn:
        assert link.split("/")[-1] not in str([tuple(p) for p in accounts.people(conn)])  # only the hash is kept
    new = office.client()
    assert post(new, link, link, password="short").status_code == 422
    assert post(new, link, link, password=PASSWORD).status_code == 303
    assert "Asha" in new.get("/").text
    assert office.client().get(link).status_code == 404
    again = post(admin, "/people", "/people", name="Asha", email="ASHA@office.example", role="viewer")
    assert again.status_code == 422 and "already on the list" in again.text


def test_expired_replaced_and_unknown_links_fail(office):
    with office.staff() as conn:
        old = accounts.invite(conn, "Late", "late@office.example", "viewer", demo.NOW - timedelta(hours=73))
        first = accounts.invite(conn, "Twice", "twice@office.example", "viewer", demo.NOW)
        accounts.password_link(conn, accounts.by_email(conn, "twice@office.example")["id"], demo.NOW)
    client = office.client()
    for token in (old, first, "nope", "x" * 200):
        assert client.get(f"/invite/{token}").status_code == 404
        assert post(client, "/login", f"/invite/{token}", password=PASSWORD).status_code == 404


def test_removing_access_ends_the_session_and_frees_the_cases(office):
    client, user_id = office.person("accountant")
    assert post(client, "/cases/K-1041", "/cases/K-1041/owner", owner=user_id).status_code == 303
    admin = office.login(ADMIN)
    assert post(admin, "/people", f"/people/{user_id}/deactivate").status_code == 303
    assert client.get("/ops", follow_redirects=False).status_code == 303
    with office.staff() as conn:
        assert "K-1041" not in accounts.owners(conn)
        email = accounts.get(conn, user_id)["email"]
    assert "do not match" in post(office.client(), "/login", "/login", email=email, password=PASSWORD).text


def test_a_role_change_applies_to_an_open_session(office):
    client, user_id = office.person("manager")
    card = office.card("low_conf_contact")
    post(office.login(ADMIN), "/people", f"/people/{user_id}/role", role="viewer")
    token = csrf_of(client.get("/ops").text)
    assert client.post(f"/ops/cards/{card}", data={"csrf": token, "decision": "approve"}).status_code == 403


def test_the_last_admin_stays(office):
    with office.staff() as conn:
        owner = accounts.by_email(conn, ADMIN)["id"]
        for other in accounts.people(conn):  # earlier tests left other admins behind
            if other["role"] == "admin" and other["id"] != owner:
                accounts.deactivate(conn, other["id"])
        accounts.invite(conn, "Pending", "pending@office.example", "admin", demo.NOW)  # has no password, so does not count
        with pytest.raises(accounts.AccountError, match="only admin"):
            accounts.deactivate(conn, owner)
        with pytest.raises(accounts.AccountError, match="only admin"):
            accounts.set_role(conn, owner, "viewer")


def test_changing_a_password_logs_out_other_devices(office):
    here, user_id = office.person("viewer")
    with office.staff() as conn:
        email = accounts.get(conn, user_id)["email"]
    there = office.login(email)
    assert "current password is wrong" in post(here, "/account", "/account/password", current="no", password="x" * 12).text
    assert post(here, "/account", "/account/password", current=PASSWORD, password="a new long one").status_code == 303
    assert here.get("/ops", follow_redirects=False).status_code == 200
    assert there.get("/ops", follow_redirects=False).status_code == 303
    office.login(email, "a new long one")


def test_login_limits_are_per_person_then_per_address(office):
    client = office.client()
    texts = [post(client, "/login", "/login", email="a@office.example", password="no").text for _ in range(6)]
    assert "Too many attempts" not in texts[4] and "Too many attempts" in texts[5]
    office.login(ADMIN)  # a colleague behind the same address still gets in
    auth.address_limiter.hits.clear()
    allowed = [auth.address_limiter.allow("testclient") for _ in range(31)]
    assert allowed == [True] * 30 + [False]
    assert "Too many attempts" in post(client, "/login", "/login", email=ADMIN, password=PASSWORD).text


# --- owners and notes ---------------------------------------------------------


def test_owners_and_the_mine_filter(office):
    one, one_id = office.person("accountant")
    two, two_id = office.person("accountant")
    post(one, "/cases/K-1052", "/cases/K-1052/owner", owner=one_id)
    refused = post(two, "/cases/K-1052", "/cases/K-1052/owner", owner=two_id)
    assert refused.status_code == 303 and "A manager can move any case" in two.get("/cases/K-1052").text
    assert "/cases/K-1052" in one.get("/?owner=mine").text and "/cases/K-1041" not in one.get("/?owner=mine").text
    assert "/cases/K-1052" not in two.get("/?owner=mine").text and "/cases/K-1052" not in two.get("/?owner=none").text
    manager, _ = office.person("manager")
    post(manager, "/cases/K-1052", "/cases/K-1052/owner", owner=two_id)
    assert "/cases/K-1052" in two.get("/?owner=mine").text
    _, viewer_id = office.person("viewer")
    post(manager, "/cases/K-1052", "/cases/K-1052/owner", owner=viewer_id)
    assert "cannot own cases" in manager.get("/cases/K-1052").text


def test_notes_are_escaped_and_never_reach_the_buyer_or_the_case(office):
    client, _ = office.person("accountant")
    post(client, "/cases/K-1041", "/cases/K-1041/notes", body="<b>Ask Ravi</b> about the PO")
    assert "&lt;b&gt;Ask Ravi" in client.get("/cases/K-1041").text
    with closing(connect(office.db)) as conn:
        token = links.create(conn, conn.execute("SELECT invoice_id FROM cases WHERE id = 'K-1041'").fetchone()[0], demo.NOW)
        assert "Ask Ravi" not in "\n".join(conn.iterdump())
    assert "Ask Ravi" not in office.client().get(f"/b/{token}").text


# --- the public demo ----------------------------------------------------------


def test_a_demo_visitor_never_meets_the_office(office):
    worker, worker_id = office.person("accountant")
    post(worker, "/cases/K-882", "/cases/K-882/notes", body="Private office note")
    card = office.card("low_conf_diagnosis")
    post(worker, "/ops", f"/ops/cards/{card}", decision="approve", note="Private card note")
    visitor = office.client()
    visitor.get("/demo")
    for path in ("/", "/ops", "/cases/K-882", "/people", "/activity", "/account"):
        html = visitor.get(path).text
        for secret in (ADMIN, "Some Accountant", "Private", "office.example", worker_id):
            assert secret not in html, (path, secret)
    assert "Meera Joshi" in visitor.get("/people").text
    before = Path(office.staff_db).read_bytes()
    for path in ("/people", "/people/U-demo-viewer/role", "/cases/K-882/notes", "/account/name", "/account/password"):
        assert post(visitor, "/", path, role="admin", name="x", body="x").status_code == 403, path
    assert Path(office.staff_db).read_bytes() == before


def test_demo_roles_switch_and_staff_cannot_use_the_switch(office):
    visitor = office.client()
    visitor.get("/demo")
    card = office.card("low_conf_contact")
    assert post(visitor, "/", "/demo/role", role="accountant").status_code == 303
    assert "Kavya Rao" in visitor.get("/ops").text
    assert post(visitor, "/ops", f"/ops/cards/{card}", decision="approve").status_code == 403
    assert visitor.get("/people").status_code == 403
    assert post(visitor, "/", "/demo/role", role="owner").status_code == 404
    viewer, _ = office.person("viewer")
    assert post(viewer, "/", "/demo/role", role="admin").status_code == 403
    assert post(viewer, "/", "/demo/reset").status_code == 403


def test_accounts_outlive_a_demo_reset_and_a_rebuilt_case_database(office, monkeypatch):
    client, user_id = office.person("accountant")
    visitor = office.client()
    visitor.get("/demo")
    assert post(visitor, "/", "/demo/reset").status_code == 303
    assert visitor.get("/ops", follow_redirects=False).status_code == 200  # the demo session survives too
    monkeypatch.setenv("RESET_ON_BOOT", "1")
    monkeypatch.setenv("SUPPLIER_PASSWORD_HASH", auth.hash_password("a different password"))
    web.create_app(office.db, mode="keyword", run_scheduler=False)
    assert client.get("/ops", follow_redirects=False).status_code == 200
    office.login(ADMIN)  # the variable only ever creates the first admin
    with office.staff() as conn:
        assert accounts.get(conn, user_id)
        with pytest.raises(Exception, match="append-only"):
            conn.execute("DELETE FROM activity")
