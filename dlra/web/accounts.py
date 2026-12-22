"""Staff accounts, case owners, team notes and the activity log, in their own SQLite file.

Kept apart from the case database on purpose: that file is rebuilt at boot and by the demo reset, and its schema is
part of the rules freeze. Notes never become evidence, so they cannot reach the model, a rule or the buyer page.

    uv run python -m dlra.web.accounts reset someone@office.example   # a one-time password link, for a locked-out admin
"""
import argparse
import hashlib
import os
import secrets
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from dlra.db import new_id, transaction, utc_iso

ROLES = {
    "viewer": "Reads everything, changes nothing. For an auditor or chartered accountant.",
    "accountant": "Works cases, writes notes and decides routine cards.",
    "manager": "Decides every card, creates payment links and assigns cases to anyone.",
    "admin": "Everything a manager can do, plus people and the activity log.",
}
INVITE_HOURS = 72
NOTE_MAX = 2000

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL UNIQUE COLLATE NOCASE,
  role TEXT NOT NULL CHECK (role IN ('viewer', 'accountant', 'manager', 'admin')),
  password_hash TEXT, active INTEGER NOT NULL DEFAULT 1, session_version INTEGER NOT NULL DEFAULT 1,
  invite_sha256 TEXT UNIQUE, invite_expires_at TEXT, created_at TEXT NOT NULL, last_login_at TEXT
);
CREATE TABLE IF NOT EXISTS assignments (
  case_id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notes (
  id TEXT PRIMARY KEY, case_id TEXT NOT NULL, user_id TEXT NOT NULL REFERENCES users(id), body TEXT NOT NULL,
  at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS notes_case ON notes (case_id);
CREATE TABLE IF NOT EXISTS activity (
  id TEXT PRIMARY KEY, at TEXT NOT NULL, user_id TEXT NOT NULL REFERENCES users(id), action TEXT NOT NULL,
  target TEXT NOT NULL DEFAULT '', detail TEXT NOT NULL DEFAULT ''
);
CREATE TRIGGER IF NOT EXISTS activity_no_update BEFORE UPDATE ON activity
BEGIN SELECT RAISE(ABORT, 'the activity log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS activity_no_delete BEFORE DELETE ON activity
BEGIN SELECT RAISE(ABORT, 'the activity log is append-only'); END;
"""

# The public demo's team. Fictional, with no passwords, in a file of its own: a demo visitor never opens the staff file.
DEMO_TEAM = [("admin", "Meera Joshi"), ("manager", "Arjun Nair"), ("accountant", "Kavya Rao"), ("viewer", "Sameer Khan")]


class AccountError(ValueError):
    """Something the person can fix; the message is shown to them."""


def staff_path(db_path: str) -> str:
    return os.environ.get("ACCOUNTS_DB_PATH") or str(Path(db_path).with_name(f"{Path(db_path).stem}-accounts.db"))


def demo_path(db_path: str) -> str:
    return str(Path(db_path).with_name(f"{Path(db_path).stem}-demo-accounts.db"))


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, isolation_level=None, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


@contextmanager
def opened(path: str) -> Iterator[sqlite3.Connection]:
    with closing(connect(path)) as conn:
        yield conn


# --- people -------------------------------------------------------------------


def get(conn, user_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def by_email(conn, email: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM users WHERE email = ?", (email.strip(),)).fetchone()


def people(conn) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM users ORDER BY active DESC, name COLLATE NOCASE").fetchall()


def assignable(conn) -> list[sqlite3.Row]:
    return [p for p in people(conn) if p["active"] and p["role"] != "viewer"]


def _existing(conn, user_id: str) -> sqlite3.Row:
    user = get(conn, user_id)
    if user is None:
        raise AccountError("There is no such person.")
    return user


def _check_role(role: str) -> None:
    if role not in ROLES:
        raise AccountError("Choose one of the four roles.")


def _clean_name(name: str) -> str:
    name = " ".join(name.split())
    if not 1 <= len(name) <= 80:
        raise AccountError("Enter a name of up to 80 characters.")
    return name


def _keep_an_admin(conn, user: sqlite3.Row) -> None:
    """Refuse to remove the last admin who can log in; an invited one who has no password yet does not count."""
    if user["role"] == "admin" and not conn.execute(
        "SELECT 1 FROM users WHERE role = 'admin' AND active = 1 AND password_hash IS NOT NULL AND id != ?",
        (user["id"],),
    ).fetchone():
        raise AccountError("This is the only admin who can log in. Make someone else an admin first.")


def create_first_admin(conn, name: str, email: str, password_hash: str, now: datetime) -> None:
    """Only into an empty file, so a changed environment variable never adds or alters an account later."""
    with transaction(conn):
        if not conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            conn.execute("INSERT INTO users (id, name, email, role, password_hash, created_at) VALUES (?, ?, ?, 'admin', ?, ?)",
                         (new_id("U"), name, email, password_hash, utc_iso(now)))


def _new_link(conn, user_id: str, now: datetime) -> str:
    token = secrets.token_urlsafe(32)
    conn.execute("UPDATE users SET invite_sha256 = ?, invite_expires_at = ? WHERE id = ?",
                 (_digest(token), utc_iso(now + timedelta(hours=INVITE_HOURS)), user_id))
    return token


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def invite(conn, name: str, email: str, role: str, now: datetime) -> str:
    """Add a person who cannot log in until they open the returned one-time link and choose a password."""
    name, email = _clean_name(name), email.strip()
    _check_role(role)
    local, _, domain = email.partition("@")
    if not local or "." not in domain or "@" in domain or len(email) > 254 or any(c.isspace() for c in email):
        raise AccountError("Enter a complete email address.")
    with transaction(conn):
        if by_email(conn, email):
            raise AccountError("Someone with that email is already on the list.")
        user_id = new_id("U")
        conn.execute("INSERT INTO users (id, name, email, role, created_at) VALUES (?, ?, ?, ?, ?)",
                     (user_id, name, email, role, utc_iso(now)))
        return _new_link(conn, user_id, now)


def password_link(conn, user_id: str, now: datetime) -> str:
    """A new one-time link. Any earlier link stops working; the current password works until this one is used."""
    with transaction(conn):
        if not _existing(conn, user_id)["active"]:
            raise AccountError("Reactivate this person first.")
        return _new_link(conn, user_id, now)


def invited(conn, token: str, now: datetime) -> sqlite3.Row | None:
    if not token or len(token) > 100:
        return None
    return conn.execute("SELECT * FROM users WHERE invite_sha256 = ? AND invite_expires_at > ? AND active = 1",
                        (_digest(token), utc_iso(now))).fetchone()


def accept_invite(conn, token: str, password_hash: str, now: datetime) -> sqlite3.Row | None:
    with transaction(conn):
        user = invited(conn, token, now)
        if user:
            set_password(conn, user["id"], password_hash)
            conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (utc_iso(now), user["id"]))
            user = get(conn, user["id"])
    return user


def rename(conn, user_id: str, name: str) -> None:
    conn.execute("UPDATE users SET name = ? WHERE id = ?", (_clean_name(name), user_id))


def set_password(conn, user_id: str, password_hash: str) -> None:
    """Also ends every open session of this person and cancels any unused link."""
    conn.execute("UPDATE users SET password_hash = ?, session_version = session_version + 1, invite_sha256 = NULL, "
                 "invite_expires_at = NULL WHERE id = ?", (password_hash, user_id))


def set_role(conn, user_id: str, role: str) -> None:
    _check_role(role)
    with transaction(conn):
        user = _existing(conn, user_id)
        if role != "admin" and user["active"]:
            _keep_an_admin(conn, user)
        conn.execute("UPDATE users SET role = ? WHERE id = ?", (role, user_id))
        if role == "viewer":  # a viewer cannot work a case
            conn.execute("DELETE FROM assignments WHERE user_id = ?", (user_id,))


def deactivate(conn, user_id: str) -> None:
    """Ends access at once and frees their cases. The row stays, so history keeps the name."""
    with transaction(conn):
        user = _existing(conn, user_id)
        if not user["active"]:
            return
        _keep_an_admin(conn, user)
        conn.execute("UPDATE users SET active = 0, password_hash = NULL, session_version = session_version + 1, "
                     "invite_sha256 = NULL, invite_expires_at = NULL WHERE id = ?", (user_id,))
        conn.execute("DELETE FROM assignments WHERE user_id = ?", (user_id,))


def reactivate(conn, user_id: str, now: datetime) -> str:
    with transaction(conn):
        _existing(conn, user_id)
        conn.execute("UPDATE users SET active = 1 WHERE id = ?", (user_id,))
        return _new_link(conn, user_id, now)


# --- cases --------------------------------------------------------------------


def owners(conn) -> dict[str, sqlite3.Row]:
    return {r["case_id"]: r for r in conn.execute(
        "SELECT a.case_id, u.id, u.name FROM assignments a JOIN users u ON u.id = a.user_id")}


def assign(conn, case_id: str, user_id: str, by: sqlite3.Row, anyone: bool, now: datetime) -> str:
    """Set or clear ('') a case's owner and return the new owner's name. Without `anyone`, a person may only take a
    free case or release their own; checked inside the transaction, so two people cannot both take one."""
    with transaction(conn):
        row = conn.execute("SELECT user_id FROM assignments WHERE case_id = ?", (case_id,)).fetchone()
        current = row["user_id"] if row else ""
        if not anyone and (current, user_id) not in {("", by["id"]), (by["id"], ""), (by["id"], by["id"])}:
            raise AccountError("You can take a free case or release your own. A manager can move any case.")
        if not user_id:
            conn.execute("DELETE FROM assignments WHERE case_id = ?", (case_id,))
            return ""
        user = _existing(conn, user_id)
        if not user["active"] or user["role"] == "viewer":
            raise AccountError(f"{user['name']} cannot own cases.")
        conn.execute("INSERT OR REPLACE INTO assignments (case_id, user_id, at) VALUES (?, ?, ?)",
                     (case_id, user_id, utc_iso(now)))
        return user["name"]


def add_note(conn, case_id: str, user_id: str, body: str, now: datetime) -> None:
    body = body.strip()
    if not 1 <= len(body) <= NOTE_MAX:
        raise AccountError(f"A note needs between 1 and {NOTE_MAX} characters.")
    conn.execute("INSERT INTO notes (id, case_id, user_id, body, at) VALUES (?, ?, ?, ?, ?)",
                 (new_id("N"), case_id, user_id, body, utc_iso(now)))


def notes(conn, case_id: str) -> list[sqlite3.Row]:
    return conn.execute("SELECT n.*, u.name FROM notes n JOIN users u ON u.id = n.user_id WHERE n.case_id = ? "
                        "ORDER BY n.rowid", (case_id,)).fetchall()


# --- activity -----------------------------------------------------------------


def log(conn, user_id: str, action: str, now: datetime, target: str = "", detail: str = "") -> None:
    conn.execute("INSERT INTO activity (id, at, user_id, action, target, detail) VALUES (?, ?, ?, ?, ?, ?)",
                 (new_id("ACT"), utc_iso(now), user_id, action, target, detail))


def activity(conn, user_id: str = "") -> list[sqlite3.Row]:
    return conn.execute("SELECT a.*, u.name FROM activity a JOIN users u ON u.id = a.user_id "
                        "WHERE ?1 = '' OR a.user_id = ?1 ORDER BY a.rowid DESC LIMIT 500", (user_id,)).fetchall()


# --- demo ---------------------------------------------------------------------


def seed_demo(path: str, now: datetime) -> None:
    """Put the demo team back to its starting point. Ids are fixed, so open demo sessions keep working."""
    with opened(path) as conn, transaction(conn):
        conn.execute("DROP TRIGGER activity_no_delete")  # this file only; connect() puts it back
        conn.execute("DELETE FROM activity")
        conn.execute("DELETE FROM notes")
        conn.execute("DELETE FROM assignments")
        conn.execute("DELETE FROM users")
        for role, name in DEMO_TEAM:
            conn.execute("INSERT INTO users (id, name, email, role, created_at) VALUES (?, ?, ?, ?, ?)",
                         (f"U-demo-{role}", name, f"{name.split()[0].lower()}@shakti-industrial.example", role, utc_iso(now)))
        for case_id, role in (("K-1077", "manager"), ("K-1060", "accountant")):
            conn.execute("INSERT INTO assignments (case_id, user_id, at) VALUES (?, ?, ?)",
                         (case_id, f"U-demo-{role}", utc_iso(now)))
        add_note(conn, "K-1077", "U-demo-accountant",
                 "Two addresses for this buyer. Please phone the number we already have before anyone replies.", now)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["reset"])
    parser.add_argument("email")
    args = parser.parse_args()
    path = staff_path(os.environ.get("DB_PATH", "demo.db"))
    if not Path(path).exists():
        raise SystemExit(f"{path} does not exist: start the app once, or set DB_PATH / ACCOUNTS_DB_PATH")
    with opened(path) as db:
        found = by_email(db, args.email)
        if found is None or not found["active"]:
            raise SystemExit("no active person with that email")
        base = (os.environ.get("BASE_URL") or "http://127.0.0.1:8000").rstrip("/")
        print(f"{base}/invite/{password_link(db, found['id'], datetime.now(UTC))}")
