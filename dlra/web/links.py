"""Magic links for the buyer page: one invoice each, 30 days, revocable. Only the token's SHA-256 is stored."""
import hashlib
import os
import secrets
import sqlite3
from datetime import datetime, timedelta

from fastapi import Request

from dlra.db import utc_iso

DAYS = 30


def base_url(request: Request) -> str:
    return (os.environ.get("BASE_URL") or str(request.base_url)).rstrip("/")


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create(conn: sqlite3.Connection, invoice_id: str, now: datetime) -> str:
    token = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO magic_links (token_sha256, invoice_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
        (digest(token), invoice_id, utc_iso(now), utc_iso(now + timedelta(days=DAYS))),
    )
    return token


def resolve(conn: sqlite3.Connection, token: str, now: datetime) -> sqlite3.Row | None:
    """The link's invoice and case, or None for unknown, expired or revoked (the caller answers a plain 404)."""
    if not token or len(token) > 100:
        return None
    return conn.execute(
        "SELECT m.token_sha256, m.invoice_id, c.id AS case_id FROM magic_links m "
        "JOIN cases c ON c.invoice_id = m.invoice_id "
        "WHERE m.token_sha256 = ? AND m.revoked = 0 AND m.expires_at > ?",
        (digest(token), utc_iso(now)),
    ).fetchone()


def revoke(conn: sqlite3.Connection, token_sha256: str) -> bool:
    return bool(conn.execute("UPDATE magic_links SET revoked = 1 WHERE token_sha256 = ?", (token_sha256,)).rowcount)


def for_invoice(conn: sqlite3.Connection, invoice_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT token_sha256, created_at, expires_at, revoked FROM magic_links WHERE invoice_id = ? ORDER BY created_at",
        (invoice_id,),
    ).fetchall()
