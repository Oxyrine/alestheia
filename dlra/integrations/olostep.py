"""Olostep: scrape a buyer's public contact page into a timestamped evidence row.

Addresses found this way start unverified and are never automatically true. One that differs from the ledger
makes the buyer's contacts conflicting; one that matches is shown as corroboration only.
Fixtures for the demo live in data/demo/signals/olostep/.

    uv run python -m dlra.integrations.olostep <case_id> <url>   # refresh one fixture (needs a key)

Env: OLOSTEP_API_KEY.
"""
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

FIXTURES = Path(__file__).resolve().parents[2] / "data" / "demo" / "signals" / "olostep"
API = "https://api.olostep.com/v1/scrapes"
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def load_fixture(case_id: str) -> dict | None:
    path = FIXTURES / f"{case_id}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def scrape(url: str, post=httpx.post) -> str:
    key = os.environ.get("OLOSTEP_API_KEY")
    if not key:
        raise RuntimeError("OLOSTEP_API_KEY is not set")
    response = post(API, headers={"Authorization": f"Bearer {key}"}, timeout=60,
                    json={"url_to_scrape": url, "formats": ["markdown"]})
    response.raise_for_status()
    result = response.json().get("result") or {}
    return result.get("markdown_content") or ""


def to_fixture(case_id: str, url: str, text: str) -> dict:
    return {"case": case_id, "url": url, "emails": sorted({e.casefold() for e in EMAIL.findall(text)}),
            "fetched": datetime.now(ZoneInfo("Asia/Kolkata")).isoformat(timespec="seconds")}


if __name__ == "__main__":
    case, url = sys.argv[1], sys.argv[2]
    fixture = to_fixture(case, url, scrape(url))
    (FIXTURES / f"{case}.json").write_text(json.dumps(fixture, indent=2) + "\n", encoding="utf-8")
    print(f"froze {case}: {fixture['emails']}")
