"""Crustdata company signals, stored as dated, unverified evidence with confidence.

A signal can only ever raise a review card (H-05): policy refuses any action whose sole basis is one.
The demo and the eval read frozen fixtures from data/demo/signals/crustdata/; nothing depends on live credits.

    uv run python -m dlra.integrations.crustdata <case_id> <company domain>   # refresh one fixture (needs a key)

Env: CRUSTDATA_API_KEY, CRUSTDATA_URL (optional override). Auth is a Bearer key plus the x-api-version header.
"""
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

FIXTURES = Path(__file__).resolve().parents[2] / "data" / "demo" / "signals" / "crustdata"
DEFAULT_URL = "https://api.crustdata.com/company/enrich"  # 2 credits per matched company
API_VERSION = "2025-11-01"


def load_fixture(case_id: str) -> dict | None:
    path = FIXTURES / f"{case_id}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def fetch(domain: str, post=httpx.post) -> dict:
    """One company's headcount block for a domain, or {} when Crustdata has no match. Live only: 2 credits per match."""
    key = os.environ.get("CRUSTDATA_API_KEY")
    if not key:
        raise RuntimeError("CRUSTDATA_API_KEY is not set")
    response = post(os.environ.get("CRUSTDATA_URL", DEFAULT_URL), timeout=30,
                    headers={"authorization": f"Bearer {key}", "x-api-version": API_VERSION},
                    json={"domains": [domain], "fields": ["basic_info", "headcount"], "exact_match": True})
    response.raise_for_status()
    results = response.json()
    for match in (results[0].get("matches") or []) if results else []:
        data = match["company_data"]
        info = data.get("basic_info") or {}
        domains = {d.casefold() for d in [info.get("primary_domain"), *(info.get("all_domains") or [])] if d}
        if domain.casefold() in domains:  # a loose match can be a different company: never attach it to a buyer
            return data
    return {}


def to_fixture(case_id: str, customer: str, raw: dict, url: str) -> dict:
    """Keep only the fields the engine shows: the quarter-on-quarter headcount change. News is not requested."""
    change = ((raw.get("headcount") or {}).get("growth_percent") or {}).get("qoq")
    return {"case": case_id, "customer": customer, "url": url,
            "fetched": datetime.now(ZoneInfo("Asia/Kolkata")).isoformat(timespec="seconds"),
            "headcount_change_pct": change, "news": ""}


if __name__ == "__main__":
    case, domain = sys.argv[1], sys.argv[2]
    fixture = to_fixture(case, "", fetch(domain), f"https://{domain}")
    (FIXTURES / f"{case}.json").write_text(json.dumps(fixture, indent=2) + "\n", encoding="utf-8")
    print(f"froze {case}")
