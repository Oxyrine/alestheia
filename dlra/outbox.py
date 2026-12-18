"""The only path to sending. Every message is authorised again at send time."""
import sqlite3
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timedelta

from dlra import engine, events, loader
from dlra.db import transaction, utc_iso
from dlra.models import Diagnosis, Fallback, State, Verdict
from dlra.policy import Policy, ProposedAction, authorise

Send = Callable[[str, str, str, str], None]  # (to, subject, body, message_id); raises if it was not sent


def _recheck(conn, row, policy: Policy, now: datetime) -> tuple[Verdict, str]:
    case = conn.execute("SELECT state, diagnosis FROM cases WHERE id = ?", (row["case_id"],)).fetchone()
    if not row["action"] or not case or not case["state"] or not case["diagnosis"]:
        return Verdict(allowed=False, rule_id="G-DIAG", reason="No diagnosed case behind this message."), ""
    bundle = loader.load_bundle(conn, row["case_id"], now, exclude_message_id=row["id"])
    context = engine.context_for(
        bundle, Diagnosis.model_validate_json(case["diagnosis"]), State(case["state"]), policy, now,
        contact_id=row["contact_id"] or "",
    )
    proposed = ProposedAction(
        action=row["action"], text=f"{row['subject']}\n{row['body']}", facts_text=row["facts_text"] or ""
    )
    return authorise(context, proposed), context.contact.email if context.contact else ""


STALE_SEND = timedelta(minutes=10)


def _mark_uncertain(conn: sqlite3.Connection, now: datetime) -> int:
    """A row left in `sending` means a flusher died between handing it to the mailer and recording the result.

    It may or may not have gone out. It is never sent again by itself: a human checks the mailbox and decides.
    """
    stale = conn.execute(
        "SELECT * FROM messages WHERE status = 'sending' AND claimed_at < ?", (utc_iso(now - STALE_SEND),)
    ).fetchall()
    for row in stale:
        with transaction(conn):
            if not conn.execute("UPDATE messages SET status = 'uncertain' WHERE id = ? AND status = 'sending'",
                                (row["id"],)).rowcount:
                continue
            engine._open_card(conn, row["case_id"], engine.Card(
                "send_uncertain", "This message may have been sent before a crash. Check the sent mailbox for "
                f"Message-ID {message_id(row['id'])} before sending it again.", "OUTBOX-UNCERTAIN", [],
                {"message_id": row["id"]},
            ))
    return len(stale)


def message_id(row_id: str) -> str:
    """Stable per message, so a copy sent twice is recognisable in any mailbox."""
    return f"<{row_id}@dlra.outbox>"


def flush(conn: sqlite3.Connection, policy: Policy, now: datetime, send: Send) -> Counter:
    """Send what the policy still allows. Safe with several flushers: each row is claimed before it is sent."""
    tally = Counter()
    tally["uncertain"] = _mark_uncertain(conn, now)
    for row in conn.execute("SELECT * FROM messages WHERE status = 'queued' ORDER BY rowid").fetchall():
        verdict, to = _recheck(conn, row, policy, now)
        if verdict.allowed:
            # claim before sending, so a crash after the mailer accepts it can never lead to an automatic resend
            if not conn.execute("UPDATE messages SET status = 'sending', claimed_at = ? WHERE id = ? AND status = 'queued'",
                                (utc_iso(now), row["id"])).rowcount:
                continue  # another flusher has it
            try:
                send(to, row["subject"], row["body"], message_id(row["id"]))
            except Exception:  # noqa: BLE001 - not sent: back to the queue; one bad address must not stall the rest
                conn.execute("UPDATE messages SET status = 'queued', claimed_at = NULL WHERE id = ?", (row["id"],))
                tally["failed"] += 1
                continue
            with transaction(conn):
                conn.execute(
                    "UPDATE messages SET status = 'sent', sent_at = ? WHERE id = ?", (utc_iso(now), row["id"])
                )
                events.append(conn, "message_sent", "outbox", {"message_id": row["id"]}, f"sent:{row['id']}",
                              row["case_id"], produced_by_agent=True, ts=now)
            tally["sent"] += 1
        elif verdict.fallback == Fallback.QUEUE:
            tally["queued"] += 1
        else:
            with transaction(conn):
                if not conn.execute("UPDATE messages SET status = 'blocked', rule_id = ? WHERE id = ? AND status = 'queued'",
                                    (verdict.rule_id, row["id"])).rowcount:
                    continue
                engine._open_card(conn, row["case_id"], engine.Card(
                    "contact_blocked", f"Held back at send time: {verdict.reason}", verdict.rule_id,
                    verdict.evidence_ids, {"message_id": row["id"]},
                ))
            tally["blocked"] += 1
    if not tally["uncertain"]:
        del tally["uncertain"]
    return tally
