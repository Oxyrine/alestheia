"""Supplier login: one user, an scrypt hash in SUPPLIER_PASSWORD_HASH, a signed session cookie.

    uv run python -m dlra.web.auth            # prompts for a password, prints the value for SUPPLIER_PASSWORD_HASH
"""
import getpass
import hashlib
import hmac
import os
import secrets
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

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


login_limiter = RateLimiter(5, 60)


def configured_hash() -> str:
    return os.environ.get("SUPPLIER_PASSWORD_HASH", "")


def demo_mode() -> bool:
    """The public demo: anyone may enter the dashboard. Synthetic data, no mail, no payment links, no uploads."""
    return os.environ.get("DEMO_MODE") == "1"


def is_supplier(request: Request) -> bool:
    # a demo session stops working the moment DEMO_MODE is turned off
    return request.session.get("user") == "supplier" and (demo_mode() or not request.session.get("demo"))


def require_supplier(request: Request) -> str:
    if not is_supplier(request):
        raise HTTPException(303, headers={"Location": f"/login?next={request.url.path}"})
    return "supplier"


def csrf_token(request: Request) -> str:
    if "csrf" not in request.session:
        request.session["csrf"] = secrets.token_urlsafe(24)
    return request.session["csrf"]


def check_csrf(request: Request, token: str) -> None:
    expected = request.session.get("csrf", "")
    if not expected or not hmac.compare_digest(expected, token or ""):
        raise HTTPException(400, "The form expired. Reload the page and try again.")


if __name__ == "__main__":
    first = getpass.getpass("Supplier password: ")
    if first != getpass.getpass("Again: ") or len(first) < 10:
        raise SystemExit("passwords differ or are shorter than 10 characters")
    print(hash_password(first))
