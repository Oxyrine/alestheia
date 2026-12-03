"""The judge-facing boot: Render runs LLM_OFFLINE=1 against the committed cache/llm/. If the cache lacks an answer
the code now asks for, a case falls back to confidence 0.60 and a different refusal. This fails CI when that happens."""
from dlra import demo, llm
from dlra.db import connect
from dlra.policy import load_policy

EXPECTED = {"K-1041": "PAPERWORK", "K-1052": "DISPUTE", "K-882": "CASH_CONSTRAINT",
            "K-1060": "PAID_UNMATCHED", "K-1077": "SILENT_UNKNOWN", "K-1089": "SILENT_UNKNOWN"}


def test_model_mode_boot_is_fully_answered_by_the_committed_cache(monkeypatch):
    monkeypatch.setenv("LLM_OFFLINE", "1")
    monkeypatch.delenv("LLM_CACHE_DIR", raising=False)
    conn = connect()
    demo.run(conn, demo.make_deps(load_policy(), lambda: demo.NOW, "llm"), "llm", say=lambda *_: None)
    got = {r["id"]: (r["state"], r["diagnosis_confidence"]) for r in conn.execute(
        "SELECT id, state, diagnosis_confidence FROM cases WHERE id IN (%s)" % ",".join("?" * len(EXPECTED)),
        tuple(EXPECTED))}
    assert {k: v[0] for k, v in got.items()} == EXPECTED
    assert all(c >= 0.7 for _, c in got.values()), f"cache miss somewhere: {got}"
    assert llm._override is None  # real cache, not a stand-in
