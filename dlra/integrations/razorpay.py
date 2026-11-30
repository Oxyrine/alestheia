"""Razorpay in test mode: payment links for confirmed instalments, and the payment webhook.

Live keys are refused unless ALLOW_LIVE=1. Creating a link goes through policy.authorise(PAYMENT_LINK) first,
in the caller. The webhook verifies X-Razorpay-Signature and is deduplicated on the event id, so a repeated
delivery stores one payment.

Env: RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET, RAZORPAY_WEBHOOK_SECRET, ALLOW_LIVE.
"""
import hashlib
import hmac
import json
import os
from collections.abc import Mapping
from datetime import UTC, datetime

import httpx

from dlra.models import Payment

API = "https://api.razorpay.com/v1"


class RazorpayError(RuntimeError):
    pass


def test_mode(env: Mapping[str, str] = os.environ) -> bool:
    return env.get("RAZORPAY_KEY_ID", "").startswith("rzp_test_")


def _keys(env: Mapping[str, str]) -> tuple[str, str]:
    key, secret = env.get("RAZORPAY_KEY_ID", ""), env.get("RAZORPAY_KEY_SECRET", "")
    if not key or not secret:
        raise RazorpayError("Razorpay keys are not set")
    if not key.startswith("rzp_test_") and env.get("ALLOW_LIVE") != "1":
        raise RazorpayError("refusing a live Razorpay key (set ALLOW_LIVE=1 to override)")
    return key, secret


def create_payment_link(
    amount_paise: int, invoice_number: str, case_id: str, description: str, env: Mapping[str, str] = os.environ,
    post=httpx.post,
) -> dict:
    """Returns {"id", "short_url"}. The notes carry the invoice number back to us in the webhook."""
    key, secret = _keys(env)
    response = post(
        f"{API}/payment_links", auth=(key, secret), timeout=30,
        json={"amount": amount_paise, "currency": "INR", "description": description[:2048],
              "notes": {"invoice_number": invoice_number, "case_id": case_id},
              "reminder_enable": False, "notify": {"sms": False, "email": False}},
    )
    if response.status_code >= 400:
        raise RazorpayError(f"Razorpay answered {response.status_code}")
    data = response.json()
    return {"id": data.get("id"), "short_url": data.get("short_url")}


def verify_signature(body: bytes, signature: str, secret: str) -> bool:
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def payment_from_event(event: dict) -> Payment | None:
    """payment_link.paid and payment.captured become a Payment; anything else is ignored."""
    if event.get("event") not in ("payment_link.paid", "payment.captured"):
        return None
    payload = event.get("payload") or {}
    payment = (payload.get("payment") or {}).get("entity") or {}
    link = (payload.get("payment_link") or {}).get("entity") or {}
    notes = {**(link.get("notes") or {}), **(payment.get("notes") or {})}
    if not payment.get("id") or not isinstance(payment.get("amount"), int) or payment["amount"] <= 0:
        raise ValueError("payment entity without an id or a positive integer amount")
    created = payment.get("created_at") or event.get("created_at")
    day = datetime.fromtimestamp(int(created), UTC).date() if created else datetime.now(UTC).date()
    number = str(notes.get("invoice_number", ""))[:40]
    return Payment(
        id=f"RZP-{payment['id']}"[:60], amount_paise=payment["amount"], value_date=day,
        utr=(payment.get("acquirer_data") or {}).get("rrn"),
        narration=f"RAZORPAY {number}".strip(), payer_name=str(notes.get("payer", ""))[:80], source="razorpay",
    )


def parse(body: bytes) -> dict:
    data = json.loads(body)
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")  # noqa: TRY004 - callers catch ValueError
    return data
