"""A crash between the mailer accepting a message and the database recording it never leads to a second send."""
import threading
import time
from datetime import timedelta

import pytest

from dlra import engine, loader, outbox, scheduler, service
from tests.test_loop import NOW, World


@pytest.fixture
def replayed():
    return World()


class Crash(BaseException):
    """Stands in for the process dying: not an Exception, so nothing in the outbox catches it."""


def _requeue(w, case_id="K-1089"):
    row = w.conn.execute("SELECT id FROM messages WHERE case_id = ? AND status = 'sent'", (case_id,)).fetchone()
    w.conn.execute("UPDATE messages SET status = 'queued', sent_at = NULL WHERE id = ?", (row["id"],))
    return row["id"]


def test_a_crash_after_sending_is_never_resent(tmp_path):
    w = World(str(tmp_path / "t.db"))
    msg = _requeue(w)
    handed = []

    def send_then_die(*message):
        handed.append(message)
        raise Crash

    with pytest.raises(Crash):
        w.flush(send=send_then_die)
    assert w.one("SELECT status FROM messages WHERE id = ?", msg) == "sending"
    assert handed[0][3] == outbox.message_id(msg)  # the mail carries a stable Message-ID

    w.flush(now=NOW + timedelta(minutes=1), send=send_then_die)  # too soon to call it stale: left alone
    assert len(handed) == 1
    tally = w.flush(now=NOW + timedelta(minutes=30), send=send_then_die)
    assert tally["uncertain"] == 1 and len(handed) == 1
    assert w.one("SELECT status FROM messages WHERE id = ?", msg) == "uncertain"
    card = w.card("K-1089", "send_uncertain")

    # the supplier checks the mailbox: it did go out
    service.decide_card(w.conn, card, "reject", w.deps, NOW + timedelta(minutes=31))
    assert w.one("SELECT status FROM messages WHERE id = ?", msg) == "sent"


def test_approving_an_uncertain_send_queues_it_for_the_policy_again(tmp_path):
    w = World(str(tmp_path / "t.db"))
    msg = _requeue(w)
    w.conn.execute("UPDATE messages SET status = 'uncertain', claimed_at = '2026-11-27T06:00:00+00:00' WHERE id = ?",
                   (msg,))
    w.conn.execute("INSERT INTO cards (id, case_id, kind, reason, payload) VALUES ('C-u', 'K-1089', 'send_uncertain', "
                   "'r', ?)", (f'{{"message_id": "{msg}"}}',))
    service.decide_card(w.conn, "C-u", "approve", w.deps, NOW)
    assert w.one("SELECT status FROM messages WHERE id = ?", msg) == "queued"


def test_a_failed_send_goes_back_to_the_queue(replayed):
    w = replayed
    msg = _requeue(w)

    def refuse(*_):
        raise OSError("smtp down")

    assert w.flush(send=refuse)["failed"] == 1
    assert w.one("SELECT status FROM messages WHERE id = ?", msg) == "queued"


def test_two_flushers_on_one_file_send_once(tmp_path):
    path = str(tmp_path / "t.db")
    w = World(path)
    _requeue(w)
    handed, gate = [], threading.Barrier(2)

    def slow_send(*message):
        handed.append(message)
        time.sleep(0.2)

    def run():
        other = World.__new__(World)
        other.conn, other.deps, other.sent = scheduler.connect(path), w.deps, []
        gate.wait()
        other.flush(send=slow_send)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(handed) == 1


def test_a_run_lease_from_a_dead_process_is_taken_over(replayed):
    w = replayed
    w.conn.execute("UPDATE cases SET running = ? WHERE id = 'K-1089'", (time.time(),))
    load = lambda conn, case_id: loader.load_bundle(conn, case_id, NOW)
    runs = engine.run_case(w.conn, "K-1089", "ev", load, w.propose, w.deps.policy, NOW)
    assert runs == []  # a live lease: the run is coalesced, not doubled
    w.conn.execute("UPDATE cases SET running = ? WHERE id = 'K-1089'", (time.time() - engine.RUN_LEASE_SECONDS - 1,))
    assert engine.run_case(w.conn, "K-1089", "ev", load, w.propose, w.deps.policy, NOW)
    assert w.one("SELECT running FROM cases WHERE id = 'K-1089'") == 0
