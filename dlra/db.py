"""SQLite through the stdlib. Parameterised queries only."""
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path

SCHEMA = Path(__file__).with_name("schema.sql")
SCHEMA_VERSION = 2  # bump when schema.sql changes in a way CREATE ... IF NOT EXISTS cannot apply to an old file


def connect(path: str | Path = ":memory:") -> sqlite3.Connection:
    """Autocommit connection. Use `with transaction(conn)` for multi-statement writes.

    One connection per thread; the web app and scheduler each open their own. Several processes may share a file:
    writers wait on each other (busy_timeout) and the outbox and the case runs claim their rows first.
    """
    conn = sqlite3.connect(path, isolation_level=None, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    fresh = not conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    if fresh:
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    return conn


def schema_version(path: str | Path) -> int | None:
    """The schema version of an existing database file, without touching it; None if there is no file."""
    if not Path(path).exists():
        return None
    conn = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


class transaction:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def __enter__(self):
        self.conn.execute("BEGIN IMMEDIATE")
        return self.conn

    def __exit__(self, exc_type, *_):
        self.conn.execute("ROLLBACK" if exc_type else "COMMIT")


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def utc_iso(when: datetime | None = None) -> str:
    return (when or datetime.now(UTC)).astimezone(UTC).isoformat()
