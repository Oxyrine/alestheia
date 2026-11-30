"""Crustdata company signals, stored as dated, unverified evidence with confidence.

A signal can only ever raise a review card (H-05): policy refuses any action whose sole basis is one.
The demo and the eval read frozen fixtures from data/demo/signals/crustdata/; nothing depends on live credits.

    uv run python -m dlra.integrations.crustdata <case_id> <company domain>   # refresh one fixture (needs a key)

Env: CRUSTDATA_API_KEY, CRUSTDATA_URL (the company endpoint: check it against the provider's current docs).
"""
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

FIXTURES = Path(__file__).resolve().parents[2] / "data" / "demo" / "signals" / "crustdata"
DEFAULT_URL = "https://api.crustdata.com/screener/company"


def load_fixture(case_id: str) -> dict | None:
    path = FIXTURES / f"{case_id}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def fetch(domain: str, get=httpx.get) -> dict:
    """Raw provider response for one company. Live only; callers freeze what they need."""
    key = os.environ.get("CRUSTDATA_API_KEY")
    if not key:
        raise RuntimeError("CRUSTDATA_API_KEY is not set")
    response = get(os.environ.get("CRUSTDATA_URL", DEFAULT_URL), params={"company_domain": domain},
                   headers={"Authorization": f"Token {key}"}, timeout=30)
    response.raise_for_status()
    return response.json()


def to_fixture(case_id: str, customer: str, raw, url: str) -> dict:
    """Keep only the fields the engine shows. Headcount change is read if the response carries it."""
    first = raw[0] if isinstance(raw, list) and raw else raw if isinstance(raw, dict) else {}
    change = first.get("headcount_qoq_pct") or first.get("employee_count_change_pct")
    return {"case": case_id, "customer": customer, "url": url,
            "fetched": datetime.now(ZoneInfo("Asia/Kolkata")).isoformat(timespec="seconds"),
            "headcount_change_pct": change, "news": first.get("news_summary", "")}


if __name__ == "__main__":
    case, domain = sys.argv[1], sys.argv[2]
    fixture = to_fixture(case, "", fetch(domain), f"https://{domain}")
    (FIXTURES / f"{case}.json").write_text(json.dumps(fixture, indent=2) + "\n", encoding="utf-8")
    print(f"froze {case}")
