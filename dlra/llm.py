"""One door to the language model: Gemini first, Groq as fallback, every answer cached on disk.

    complete_json(prompt_id, vars, schema) -> dict

- Temperature 0. The cache key is sha256(rendered prompt + schema), so the same input always gets the
  same answer and the evaluation can be re-run for free.
- LLM_OFFLINE=1 reads only the cache. A miss raises LLMUnavailable, which callers treat as "no model"
  (diagnosis confidence then caps at 0.6 and drafts fall back to templates).
- Nothing in this module decides anything. It returns JSON; code checks it.

Both providers are used on free tiers, so each call is guarded: a per-day budget, a cool-down after a 429 or 5xx, a
prompt-size limit and an output cap. A provider that is skipped is just a provider that did not answer: the next one
is tried, and when none is left the caller falls back to the rules (LLMUnavailable).

Env: GEMINI_API_KEY, GEMINI_MODEL, GROQ_API_KEY, GROQ_MODEL, LLM_OFFLINE, LLM_CACHE_DIR, LLM_RPM_GEMINI, LLM_RPM_GROQ,
LLM_DAILY_GEMINI, LLM_DAILY_GROQ (calls a day), LLM_MAX_CHARS_GEMINI, LLM_MAX_CHARS_GROQ (prompt size), LLM_MAX_OUT.
"""
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import httpx

from dlra.db import new_id, utc_iso

ROOT = Path(__file__).resolve().parent.parent
PROMPTS = Path(__file__).resolve().parent / "prompts"
DEFAULT_CACHE = ROOT / "cache" / "llm"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"


class LLMUnavailable(RuntimeError):
    """No provider answered (offline with a cache miss, no keys, or both providers failed)."""


# (prompt_id, rendered prompt, schema) -> parsed JSON. Tests install one with `use(...)`.
Override = Callable[[str, str, dict], dict]
_override: Override | None = None


@contextmanager
def use(fake: Override) -> Iterator[None]:
    """Answer every call with `fake` instead of a provider (tests and the offline demo stand-in)."""
    global _override
    previous, _override = _override, fake
    try:
        yield
    finally:
        _override = previous


def render(prompt_id: str, variables: dict) -> str:
    """prompts/<id>.md with {{name}} replaced. Unknown placeholders are an error, not a silent blank."""
    text = (PROMPTS / f"{prompt_id}.md").read_text(encoding="utf-8")

    def fill(match: re.Match) -> str:
        name = match.group(1)
        if name not in variables:
            raise KeyError(f"prompt {prompt_id} needs {{{{{name}}}}}")
        value = variables[name]
        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=1)

    return re.sub(r"\{\{(\w+)\}\}", fill, text)


def cache_key(prompt: str, schema: dict) -> str:
    return hashlib.sha256((prompt + "\n" + json.dumps(schema, sort_keys=True)).encode()).hexdigest()


def _cache_dir() -> Path:
    return Path(os.environ.get("LLM_CACHE_DIR") or DEFAULT_CACHE)


def _offline() -> bool:
    return os.environ.get("LLM_OFFLINE", "0") == "1"


def available() -> bool:
    """True if a call could reach a provider (cache hits work either way)."""
    return _override is not None or (not _offline() and bool(_providers()))


class _Bucket:
    """At most `rpm` calls a minute per provider. ponytail: per process; free tiers are per key."""

    def __init__(self, rpm: int):
        self.gap, self.next, self.lock = 60 / max(rpm, 1), 0.0, threading.Lock()

    def wait(self) -> None:
        with self.lock:
            now = time.monotonic()
            delay, self.next = max(0.0, self.next - now), max(now, self.next) + self.gap
        if delay:
            time.sleep(delay)


_buckets: dict[str, _Bucket] = {}


def _bucket(name: str) -> _Bucket:
    if name not in _buckets:
        _buckets[name] = _Bucket(int(os.environ.get(f"LLM_RPM_{name.upper()}", "10" if name == "gemini" else "30")))
    return _buckets[name]


# Free-tier guardrails. Defaults sit below typical free limits; set the env vars to your own plan's numbers.
DAILY = {"gemini": 200, "groq": 500}
MAX_CHARS = {"gemini": 120_000, "groq": 18_000}  # Groq's free tokens-per-minute is the tight one
_guard = threading.Lock()
_spent: dict[str, list] = {}  # name -> [UTC date, calls made]
_cooling: dict[str, float] = {}  # name -> monotonic time it may be tried again


def _limit(kind: dict, prefix: str, name: str) -> int:
    return int(os.environ.get(f"{prefix}_{name.upper()}", kind[name]))


def _calls_today(name: str) -> int:
    today = datetime.now(UTC).date()
    entry = _spent.setdefault(name, [today, 0])
    if entry[0] != today:
        entry[:] = [today, 0]
    return entry[1]


def _skip_reason(name: str, prompt: str) -> str:
    """Why this provider should not be asked right now, or an empty string. Counts the call when it may go ahead."""
    with _guard:
        if time.monotonic() < _cooling.get(name, 0.0):
            return "cooling down after a rate limit"
        if _calls_today(name) >= _limit(DAILY, "LLM_DAILY", name):
            return "daily budget used"
        if len(prompt) > _limit(MAX_CHARS, "LLM_MAX_CHARS", name):
            return "prompt too large for its free tier"
        _spent[name][1] += 1
    return ""


def _cool_down(name: str, error: Exception) -> None:
    """After a 429 or 5xx, leave the provider alone for Retry-After seconds (default 60, at most 300)."""
    if not isinstance(error, httpx.HTTPStatusError) or error.response.status_code not in (429, 500, 502, 503, 504):
        return
    try:
        wait = float(error.response.headers.get("retry-after", 60))
    except ValueError:
        wait = 60.0
    with _guard:
        _cooling[name] = time.monotonic() + min(max(wait, 5.0), 300.0)


def status() -> dict:
    """What the page may say about the model: which providers, how much of today's budget, and whether any is left."""
    online = not _offline()
    rows = []
    with _guard:
        for name, _call in _providers():
            used, limit = _calls_today(name), _limit(DAILY, "LLM_DAILY", name)
            rows.append({"name": name, "used": used, "limit": limit,
                         "cooling": time.monotonic() < _cooling.get(name, 0.0), "spent": used >= limit})
    return {"live": online and bool(rows), "providers": rows,
            "exhausted": online and bool(rows) and all(r["spent"] or r["cooling"] for r in rows)}


MODEL_BADGES = {
    "live": "AI model live (free tier)",
    "exhausted": "AI model: free tier used up, rules only",
    "replay": "AI: replaying saved model answers",
    "off": "AI off: keyword rules",
}


def model_state(mode: str) -> str:
    """What the model is really doing, for every page that mentions it.

    live: a provider is configured and online. exhausted: it is, but today's budget is spent or it is cooling down.
    replay: the pipeline is the model one, but no provider can be reached (LLM_OFFLINE=1 or no key), so only answers
    already saved in cache/llm/ are used. off: the keyword pipeline, no model at all.
    """
    if mode != "llm":
        return "off"
    now = status()
    if not now["live"]:
        return "replay"
    return "exhausted" if now["exhausted"] else "live"


def _gemini(prompt: str, schema: dict) -> tuple[str, str]:
    model = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
    _bucket("gemini").wait()
    response = httpx.post(
        GEMINI_URL.format(model=model),
        headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]},  # a header, so the key never lands in a URL log
        json={
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json",
                                 "maxOutputTokens": int(os.environ.get("LLM_MAX_OUT", "4096"))},
        },
        timeout=60,
    )
    response.raise_for_status()
    return model, response.json()["candidates"][0]["content"]["parts"][0]["text"]


def _groq(prompt: str, schema: dict) -> tuple[str, str]:
    model = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
    _bucket("groq").wait()
    response = httpx.post(
        GROQ_URL,
        headers={"Authorization": f"Bearer {os.environ['GROQ_API_KEY']}"},
        json={
            "model": model, "temperature": 0, "response_format": {"type": "json_object"},
            "max_tokens": int(os.environ.get("LLM_MAX_OUT", "4096")),
            "messages": [{"role": "system", "content": "Reply with one JSON object and nothing else."},  # json_object mode needs the word
                         {"role": "user", "content": prompt}],
        },
        timeout=60,
    )
    response.raise_for_status()
    return model, response.json()["choices"][0]["message"]["content"]


def _providers() -> list[tuple[str, Callable[[str, dict], tuple[str, str]]]]:
    out = []
    if os.environ.get("GEMINI_API_KEY"):
        out.append(("gemini", _gemini))
    if os.environ.get("GROQ_API_KEY"):
        out.append(("groq", _groq))
    return out


def _parse(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):  # some models fence JSON even when asked not to
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    value = json.loads(text)
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")  # noqa: TRY004 - callers catch ValueError
    return value


def _log(conn: sqlite3.Connection | None, key: str, provider: str, model: str, started: float, cached: bool) -> None:
    if conn is None:
        return
    conn.execute(
        "INSERT INTO llm_calls (id, prompt_sha256, provider, model, latency_ms, cached, ts) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (new_id("LLM"), key, provider, model, int((time.monotonic() - started) * 1000), int(cached), utc_iso()),
    )


def complete_json(
    prompt_id: str, variables: dict, schema: dict, conn: sqlite3.Connection | None = None
) -> dict:
    """Render, look up the cache, else ask Gemini then Groq. Raises LLMUnavailable."""
    prompt = render(prompt_id, variables)
    started = time.monotonic()
    if _override is not None:
        return _override(prompt_id, prompt, schema)

    key = cache_key(prompt, schema)
    path = _cache_dir() / f"{key}.json"
    if path.exists():
        entry = json.loads(path.read_text(encoding="utf-8"))
        _log(conn, key, entry.get("provider", ""), entry.get("model", ""), started, True)
        return entry["response"]
    if _offline():
        raise LLMUnavailable(f"LLM_OFFLINE=1 and no cached answer for {prompt_id}")

    errors = []
    for name, call in _providers():
        if (why := _skip_reason(name, prompt)):
            errors.append(f"{name}: {why}")
            continue
        try:
            model, text = call(prompt, schema)
            value = _parse(text)
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as error:  # 429s included: try the next one
            _cool_down(name, error)
            errors.append(f"{name}: {type(error).__name__}")
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"prompt_id": prompt_id, "provider": name, "model": model, "response": value},
                       ensure_ascii=False, indent=1) + "\n",
            encoding="utf-8",
        )
        _log(conn, key, name, model, started, False)
        return value
    raise LLMUnavailable("no LLM provider answered" + (f" ({'; '.join(errors)})" if errors else ": no API keys set"))
