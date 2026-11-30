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
