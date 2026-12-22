"""Who is signed in and what they may do: scrypt passwords, a signed session cookie, four roles.

People live in web/accounts.py. The first admin comes from SUPPLIER_PASSWORD_HASH and ADMIN_EMAIL.

    uv run python -m dlra.web.auth            # prompts for a password, prints the value for SUPPLIER_PASSWORD_HASH
"""
import getpass
import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from collections import defaultdict, deque
from collections.abc import Callable

from fastapi import HTTPException, Request

from dlra.web import accounts

N, R, P = 2**14, 8, 1


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=N, r=R, p=P, dklen=32)
    return f"scrypt${N}${R}${P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        got = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p),
                             dklen=len(bytes.fromhex(digest)))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got.hex(), digest)


class RateLimiter:
    """ponytail: in-memory, one process. Move to the database if the service ever runs more than one worker."""

    def __init__(self, limit: int, seconds: int):
        self.limit, self.seconds, self.hits = limit, seconds, defaultdict(deque)

    def allow(self, key: str) -> bool:
        now, hits = time.monotonic(), self.hits[key]
        while hits and now - hits[0] > self.seconds:
            hits.popleft()
        if len(hits) >= self.limit:
            return False
        hits.append(now)
        return True


# Per account, and wider per address: a whole office shares one address and signs in at nine.
login_limiter = RateLimiter(5, 60)
address_limiter = RateLimiter(30, 60)
UNKNOWN = hash_password(secrets.token_urlsafe(16))  # checked when there is no such account, so timing says nothing

# Every role may read. These are the things a role may also do.
PERMISSIONS = {
    "viewer": frozenset(),
    "accountant": frozenset({"work", "routine"}),
    "manager": frozenset({"work", "routine", "sensitive"}),
    "admin": frozenset({"work", "routine", "sensitive", "people"}),
}
# Everything else needs a manager: a contact change can redirect money, a concession gives it away, and a reissued
# invoice, a formal notice or a distress review speaks for the firm. So does any new kind until someone lists it here.
ROUTINE_CARDS = {"ambiguous_allocation", "contact_blocked", "dispute_dossier", "low_conf_diagnosis", "promise_broken",
                 "send_uncertain"}


class Denied(Exception):
    """Signed in, but not allowed. The app answers with a 403 page."""


def configured_hash() -> str:
    return os.environ.get("SUPPLIER_PASSWORD_HASH", "")


def demo_mode() -> bool:
    """The public demo: anyone may enter the dashboard. Synthetic data, no mail, no payment links, no uploads."""
    return os.environ.get("DEMO_MODE") == "1"


def password_problem(password: str) -> str:
    return "" if 10 <= len(password) <= 200 else "Use between 10 and 200 characters."


def team_path(request: Request) -> str:
    """A demo session only ever opens the demo team's file."""
    state = request.app.state
    return state.demo_accounts if request.session.get("demo") else state.staff_accounts


async def team(request: Request):
    """The accounts file this session may use, as a route dependency."""
    with accounts.opened(team_path(request)) as conn:
        yield conn


def current_user(request: Request) -> sqlite3.Row | None:
    """Read from the file on every request, so a changed role or a removed person takes effect at once."""
    if not hasattr(request.state, "user"):
        request.state.user = None
        user_id = request.session.get("uid")
        # a demo session stops working the moment DEMO_MODE is turned off
        if user_id and (demo_mode() or not request.session.get("demo")):
            with accounts.opened(team_path(request)) as conn:
                user = accounts.get(conn, user_id)
            if user and user["active"] and user["session_version"] == request.session.get("v"):
                request.state.user = user
    return request.state.user


def sign_in(request: Request, user: sqlite3.Row, demo: bool = False) -> None:
    request.session.clear()
    request.session.update(uid=user["id"], v=user["session_version"])
    if demo:
        request.session["demo"] = True


def can(user: sqlite3.Row | None, permission: str) -> bool:
    return user is not None and permission in PERMISSIONS[user["role"]]


def card_permission(kind: str, close_dispute: bool = False) -> str:
    return "routine" if kind in ROUTINE_CARDS and not close_dispute else "sensitive"


def require(permission: str = "") -> Callable[[Request], sqlite3.Row]:
    """A route dependency: signed in, and holding the permission if one is named."""
    def check(request: Request) -> sqlite3.Row:
        user = current_user(request)
        if user is None:
            raise HTTPException(303, headers={"Location": f"/login?next={request.url.path}"})
        if permission and not can(user, permission):
            raise Denied
        return user
    return check


def not_in_demo(request: Request) -> None:
    if request.session.get("demo"):
        raise Denied("This is off in the public demo, because everyone would see what you type.")


def csrf_token(request: Request) -> str:
    if "csrf" not in request.session:
        request.session["csrf"] = secrets.token_urlsafe(24)
    return request.session["csrf"]


def check_csrf(request: Request, token: str) -> None:
    expected = request.session.get("csrf", "")
    if not expected or not hmac.compare_digest(expected, token or ""):
        raise HTTPException(400, "The form expired. Reload the page and try again.")


if __name__ == "__main__":
    first = getpass.getpass("First admin's password: ")
    if first != getpass.getpass("Again: ") or len(first) < 10:
        raise SystemExit("passwords differ or are shorter than 10 characters")
    print(hash_password(first))
