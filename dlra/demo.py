"""The six demo cases, read from the files under data/demo/ by the real pipeline.

History (ledger, earlier email threads, documents) is loaded first and does not wake the engine. Then the live
inputs arrive one at a time, each followed by a dispatch and an outbox flush:

    uv run python -m dlra.demo [--step] [--db demo.db] [--mode llm|keyword]
"""
import argparse
import json
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from dlra import diagnose, draft, extract, outbox, reconstruct, service
from dlra.db import connect
from dlra.engine import describe
from dlra.policy import Policy, load_policy

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 11, 27, 12, 0, tzinfo=IST)  # Friday, in business hours: the demo clock
DEMO = reconstruct.DEMO


def case_numbers(root: Path = DEMO) -> set[str]:
    """The data names its cases: K-<n>.eml, K-<n>-payment-report.json, signals/<provider>/K-<n>.json."""
    names = {p.stem for p in (root / "emails").glob("K-*.eml")}
    names |= {p.name.split("-payment")[0] for p in (root / "buyer_page").glob("K-*.json")}
    names |= {p.stem for p in (root / "signals").rglob("K-*.json")}
    return {"INV-" + n.removeprefix("K-") for n in names}


def make_deps(policy: Policy, clock: Callable[[], datetime], mode: str = "llm") -> service.Deps:
    """mode llm: the agent (model with code checks). keyword: no model at all (the rules-only pipeline)."""
    if mode == "keyword":
        return service.Deps(policy=policy, propose=diagnose.make_proposer(policy, clock, "rules_only"),
                            draft=draft.make_drafter(policy, use_llm=False))
    return service.Deps(policy=policy, propose=diagnose.make_proposer(policy, clock, "agent"),
                        draft=draft.make_drafter(policy))


def load_history(conn, mode: str = "llm", root: Path = DEMO) -> reconstruct.Report:
    report = reconstruct.load_ledger(conn, root / "ledger" / "ledger.xlsx", case_numbers(root))
    for path in sorted((root / "emails").glob("earlier-*.eml")):
        reconstruct.ingest_email(conn, extract.parse_eml(path.read_bytes()), mode, report)
    # purchase orders first, so an invoice without a PO can see that ours is on file
    pdfs = sorted((root / "pdfs").glob("*.pdf"), key=lambda p: (not p.name.startswith("PO_"), p.name))
    for path in pdfs:
        reconstruct.ingest_pdf(conn, path.name, extract.pdf_text(path), mode, NOW.replace(hour=9), report,
                               raw=path.read_bytes())
    reconstruct.link_po_documents(conn, NOW.replace(hour=9), report)
    reconstruct.mark_history_processed(conn)
    return report


def live_steps(conn, mode: str, report: reconstruct.Report, root: Path = DEMO) -> list[tuple[str, str, Callable]]:
    """(label, case id, feed) in demo order."""
    def email(case_id: str):
        return lambda: reconstruct.ingest_email(
            conn, extract.parse_eml((root / "emails" / f"{case_id}.eml").read_bytes()), mode, report)

    def signal(provider: str, case_id: str):
        data = json.loads((root / "signals" / provider / f"{case_id}.json").read_text(encoding="utf-8"))
        return lambda: reconstruct.ingest_signal(conn, provider, data, report)

    def dispute():
        reconstruct.queue_age_based_reminder(conn, "K-1052")
        email("K-1052")()

    def transfer():
        reconstruct.ingest_bank_csv(conn, root / "bank" / "statement.csv", report)
        data = json.loads((root / "buyer_page" / "K-1060-payment-report.json").read_text(encoding="utf-8"))
        reconstruct.ingest_buyer_report(conn, "K-1060", data, report)

    def contact():
        email("K-1077")()
        signal("olostep", "K-1077")()

    return [
        ("1 missing PO", "K-1041", email("K-1041")),
        ("2 damaged goods", "K-1052", dispute),
        ("3 fee-waiver promise", "K-882", email("K-882")),
        ("4 unreferenced transfer", "K-1060", transfer),
        ("5 conflicting contact", "K-1077", contact),
        ("6 distress signal", "K-1089", signal("crustdata", "K-1089")),
    ]


def run(conn, deps: service.Deps, mode: str = "llm", say=print, pause=lambda: None, now: datetime = NOW,
        send=None) -> list[tuple[str, str, str]]:
    """Load the demo into `conn` and replay it. Returns what the outbox handed to `send`."""
    sent: list[tuple[str, str, str]] = []
    send = send or (lambda *message: sent.append(message))
    report = load_history(conn, mode)
    for label, case_id, feed in live_steps(conn, mode, report):
        pause()
        feed()
        runs = [r for c, r in service.dispatch(conn, deps, now) if c == case_id]
        tally = outbox.flush(conn, deps.policy, now, send)
        say(f"== {label} ({case_id})")
        if runs:
            say(describe(runs[-1]))
        for row in conn.execute("SELECT intent, rule_id FROM messages WHERE case_id = ? AND status = 'blocked'",
                                (case_id,)):
            say(f"  blocked  queued {row['intent']} [{row['rule_id']}]")
        say(f"  outbox   {dict(tally) or 'nothing to send'}\n")
    if report.notes:
        say("notes: " + "; ".join(report.notes))
    return sent


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", default=":memory:", help="SQLite file; rebuilt from scratch")
    parser.add_argument("--mode", choices=("llm", "keyword"), default="llm")
    parser.add_argument("--step", action="store_true", help="wait for Enter before each case")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if args.db != ":memory:":
        path = Path(args.db)
        if path.exists() and path.suffix != ".db":
            parser.error("refusing to overwrite a file that is not a .db")
        path.unlink(missing_ok=True)
    conn = connect(args.db)
    deps = make_deps(load_policy(), lambda: NOW, args.mode)
    sent = run(conn, deps, args.mode, pause=(lambda: input("Enter to continue")) if args.step else (lambda: None))
    print(f"{len(sent)} messages handed to the (fake) mailer: {', '.join(to for to, _, _ in sent)}")


if __name__ == "__main__":
    main()
