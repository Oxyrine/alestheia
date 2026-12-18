import json

import httpx
import pytest

from dlra import llm


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_CACHE_DIR", str(tmp_path))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    return tmp_path


def test_render_refuses_a_missing_variable():
    with pytest.raises(KeyError):
        llm.render("diagnose", {"facts": {}})


def test_offline_miss_is_unavailable_and_a_hit_is_served(cache, monkeypatch):
    monkeypatch.setenv("LLM_OFFLINE", "1")
    variables = {"facts": {"x": 1}, "evidence": "(none)"}
    with pytest.raises(llm.LLMUnavailable):
        llm.complete_json("diagnose", variables, {})
    key = llm.cache_key(llm.render("diagnose", variables), {})
    (cache / f"{key}.json").write_text(json.dumps({"provider": "gemini", "response": {"state": "DISPUTE"}}))
    assert llm.complete_json("diagnose", variables, {}) == {"state": "DISPUTE"}


def test_no_keys_means_unavailable(cache, monkeypatch):
    monkeypatch.setenv("LLM_OFFLINE", "0")
    assert not llm.available()
    with pytest.raises(llm.LLMUnavailable, match="no API keys"):
        llm.complete_json("diagnose", {"facts": {}, "evidence": ""}, {})


def test_gemini_failure_falls_back_to_groq_and_caches(cache, monkeypatch):
    monkeypatch.setenv("LLM_OFFLINE", "0")

    def broken(prompt, schema):
        raise httpx.HTTPStatusError("429", request=httpx.Request("POST", "https://x"), response=httpx.Response(429))

    monkeypatch.setattr(llm, "_providers", lambda: [("gemini", broken),
                                                    ("groq", lambda p, s: ("m", '```json\n{"ok": true}\n```'))])
    assert llm.complete_json("diagnose", {"facts": {}, "evidence": ""}, {}) == {"ok": True}
    [entry] = [json.loads(p.read_text()) for p in cache.glob("*.json")]
    assert entry["provider"] == "groq"
    monkeypatch.setattr(llm, "_providers", list)  # now served from the cache, no provider needed
    assert llm.complete_json("diagnose", {"facts": {}, "evidence": ""}, {}) == {"ok": True}


def test_override_is_scoped():
    with llm.use(lambda *_: {"fake": True}):
        assert llm.complete_json("diagnose", {"facts": {}, "evidence": ""}, {}) == {"fake": True}
    assert llm._override is None


@pytest.fixture
def fresh_guard():
    llm._spent.clear()
    llm._cooling.clear()
    yield
    llm._spent.clear()
    llm._cooling.clear()


ASK = ("diagnose", {"facts": {}, "evidence": ""}, {})


def test_a_spent_budget_skips_to_the_next_provider(cache, monkeypatch, fresh_guard):
    monkeypatch.setenv("LLM_OFFLINE", "0")
    monkeypatch.setenv("LLM_DAILY_GEMINI", "1")
    asked = []
    monkeypatch.setattr(llm, "_providers", lambda: [
        ("gemini", lambda p, s: asked.append("gemini") or ("m", '{"n": 1}')),
        ("groq", lambda p, s: asked.append("groq") or ("m", '{"n": 2}'))])
    assert llm.complete_json(*ASK[:2], {"a": 1}) == {"n": 1}
    assert llm.complete_json(*ASK[:2], {"a": 2}) == {"n": 2}  # a different schema is a different cache key
    assert asked == ["gemini", "groq"]
    assert llm.status()["providers"][0]["spent"] is True


def test_a_rate_limit_cools_the_provider_and_both_spent_means_unavailable(cache, monkeypatch, fresh_guard):
    monkeypatch.setenv("LLM_OFFLINE", "0")
    monkeypatch.setenv("LLM_DAILY_GROQ", "0")
    calls = []

    def limited(prompt, schema):
        calls.append(1)
        raise httpx.HTTPStatusError("429", request=httpx.Request("POST", "https://x"),
                                    response=httpx.Response(429, headers={"retry-after": "30"}))

    monkeypatch.setattr(llm, "_providers", lambda: [("gemini", limited), ("groq", lambda p, s: ("m", "{}"))])
    with pytest.raises(llm.LLMUnavailable, match="gemini: HTTPStatusError; groq: daily budget used"):
        llm.complete_json(*ASK)
    with pytest.raises(llm.LLMUnavailable, match="gemini: cooling down"):
        llm.complete_json(*ASK[:2], {"b": 1})
    assert len(calls) == 1  # the second request never reached the provider
    assert llm.status()["exhausted"] is True


def test_an_oversized_prompt_is_not_sent_to_a_small_tier(cache, monkeypatch, fresh_guard):
    monkeypatch.setenv("LLM_OFFLINE", "0")
    monkeypatch.setenv("LLM_MAX_CHARS_GROQ", "50")
    monkeypatch.setattr(llm, "_providers", lambda: [("groq", lambda p, s: ("m", "{}"))])
    with pytest.raises(llm.LLMUnavailable, match="prompt too large"):
        llm.complete_json(*ASK)


def test_model_state_never_claims_a_live_model_it_does_not_have(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setenv("LLM_OFFLINE", "1")
    assert llm.model_state("llm") == "replay"  # the hosted demo's old setting: cached answers, not a live model
    assert llm.model_state("keyword") == "off"
    monkeypatch.setenv("LLM_OFFLINE", "0")
    assert llm.model_state("llm") == "live"
    monkeypatch.setenv("LLM_DAILY_GEMINI", "0")
    assert llm.model_state("llm") == "exhausted"
    monkeypatch.delenv("GEMINI_API_KEY")
    assert llm.model_state("llm") == "replay"
    assert "live" not in llm.MODEL_BADGES["replay"] and "on" not in llm.MODEL_BADGES["replay"].split()
