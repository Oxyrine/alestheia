"""One door to the language model: Gemini first, Groq as fallback, every answer cached on disk.

    complete_json(prompt_id, vars, schema) -> dict

- Temperature 0. The cache key is sha256(rendered prompt + schema), so the same input always gets the
  same answer and the evaluation can be re-run for free.
- LLM_OFFLINE=1 reads only the cache. A miss raises LLMUnavailable, which callers treat as "no model"
  (diagnosis confidence then caps at 0.6 and drafts fall back to templates).
- Nothing in this module decides anything. It returns JSON; code checks it.

Env: GEMINI_API_KEY, GEMINI_MODEL, GROQ_API_KEY, GROQ_MODEL, LLM_OFFLINE, LLM_CACHE_DIR, LLM_RPM_GEMINI, LLM_RPM_GROQ.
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


RETRY_WAITS = (5, 15, 40)  # seconds; free tiers answer 429 and 503 under load, briefly


_exhausted: set[str] = set()  # providers whose daily quota ran out in this process: skip them, don't wait


def _post(name: str, url: str, **kwargs) -> httpx.Response:
    """POST with backoff on 429 and 5xx. A daily quota or any other error fails at once."""
    if name in _exhausted:
        raise httpx.HTTPError(f"{name}: daily quota exhausted earlier in this run")
    for wait in (*RETRY_WAITS, None):
        _bucket(name).wait()
        response = httpx.post(url, timeout=90, **kwargs)
        if response.status_code == 429 and "PerDay" in response.text:
            _exhausted.add(name)  # waiting minutes will not help a per-day limit
            break
        if response.status_code != 429 and response.status_code < 500 or wait is None:
            break
        time.sleep(wait)
    response.raise_for_status()
    return response


def _gemini(prompt: str, schema: dict) -> tuple[str, str]:
    model = os.environ.get("GEMINI_MODEL", "gemini-3.6-flash")
    response = _post(
        "gemini", GEMINI_URL.format(model=model),
        headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]},  # a header, so the key never lands in a URL log
        json={
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
        },
    )
    return model, response.json()["candidates"][0]["content"]["parts"][0]["text"]


def _groq(prompt: str, schema: dict) -> tuple[str, str]:
    model = os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile")
    response = _post(
        "groq", GROQ_URL,
        headers={"Authorization": f"Bearer {os.environ['GROQ_API_KEY']}"},
        json={
            "model": model, "temperature": 0, "response_format": {"type": "json_object"},
            "messages": [{"role": "user", "content": prompt}],
        },
    )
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
        try:
            model, text = call(prompt, schema)
            value = _parse(text)
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as error:  # 429s included: try the next one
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
