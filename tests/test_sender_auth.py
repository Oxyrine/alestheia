"""A From line alone never verifies a contact: only a pass the receiving server recorded counts."""
from dlra import demo, extract, loader, reconstruct
from dlra.db import connect

RAW = (demo.DEMO / "emails" / "earlier-KAV.eml").read_bytes()


def _strip_auth(raw: bytes) -> bytes:
    head, _, body = raw.partition(b"\n\n")
    lines = head.split(b"\n")
    kept, skip = [], False
    for line in lines:
        if line.startswith(b"Authentication-Results:"):
            skip = True
            continue
        if skip and line[:1] in (b" ", b"\t"):
            continue
        skip = False
        kept.append(line)
    return b"\n".join(kept) + b"\n\n" + body


def test_header_rules():
    ok = "mx.supplier.example; dmarc=pass header.from=kaveri-agro.example"
    assert extract.sender_authenticated(ok, "a@kaveri-agro.example")
    assert extract.sender_authenticated("mx; dkim=pass header.d=kaveri-agro.example", "a@kaveri-agro.example")
    assert not extract.sender_authenticated(None, "a@kaveri-agro.example")
    assert not extract.sender_authenticated("mx; dmarc=fail header.from=kaveri-agro.example", "a@kaveri-agro.example")
    assert not extract.sender_authenticated("mx; dkim=pass header.d=attacker.example", "a@kaveri-agro.example")
    assert not extract.sender_authenticated(ok, "a@kaveri-agro.example", authserv_id="mx.other.example")


def test_demo_mail_is_authenticated_and_a_stripped_copy_is_not():
    assert extract.parse_eml(RAW).authenticated
    assert not extract.parse_eml(_strip_auth(RAW)).authenticated


def _contact_status(raw: bytes) -> dict:
    conn = connect()
    report = reconstruct.load_ledger(conn, demo.DEMO / "ledger" / "ledger.xlsx", demo.case_numbers())
    reconstruct.ingest_email(conn, extract.parse_eml(raw), "keyword", report)
    case_id = next(r["id"] for r in conn.execute(
        "SELECT c.id FROM cases c JOIN invoices i ON i.id = c.invoice_id WHERE i.customer_id = 'KAV'"))
    bundle = loader.load_bundle(conn, case_id, demo.NOW)
    return {c.email: c.status for c in bundle.contacts}


def test_spoofed_from_line_leaves_the_ledger_contact_unverified():
    assert set(_contact_status(_strip_auth(RAW)).values()) == {"unverified"}
    assert "verified" in _contact_status(RAW).values()
