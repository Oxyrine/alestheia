"""The public pages: no token needed, rule text comes from rules.py, nothing else is exposed."""
from html import escape

import pytest
from fastapi.testclient import TestClient

from dlra.about import CASES
from dlra.db import connect
from dlra.rules import RULE_TABLE, rule_text
from dlra.serve import create_app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("ABOUT_VIDEO_URL", raising=False)
    monkeypatch.setenv("DLRA_MODE", "keyword")  # the page claims what the rules refuse; that must not depend on a model
    monkeypatch.setenv("BASE_URL", "https://dlra.example/")
    client = TestClient(create_app(str(tmp_path / "about.db")))
    client.db_path = str(tmp_path / "about.db")
    return client


def test_about_is_public_and_renders_every_rule(client):
    page = client.get("/about")
    assert page.status_code == 200
    for state, row in RULE_TABLE.items():
        assert f'id="rule-{state}"' in page.text
        for rule in (*row.allowed.values(), *row.forbidden.values()):
            assert rule.id in page.text and escape(rule.text) in page.text
    assert escape(rule_text("H-02")) in page.text
    assert "{{" not in page.text


def test_case_links_point_at_rows_that_exist(client):
    text = client.get("/about").text
    targets = {part.split('"')[0] for part in text.split('href="#')[1:]}
    assert all(f'id="{target}"' in text for target in targets)


def test_meta_uses_the_base_url(client):
    text = client.get("/about").text
    assert 'content="https://dlra.example/og.png"' in text
    assert 'href="https://dlra.example/about"' in text


def test_video_section_appears_only_for_an_https_url(client, monkeypatch):
    assert "<iframe" not in client.get("/about").text
    monkeypatch.setenv("ABOUT_VIDEO_URL", "javascript:alert(1)")
    assert "<iframe" not in client.get("/about").text
    monkeypatch.setenv("ABOUT_VIDEO_URL", "https://video.example/embed/1")
    assert '<iframe src="https://video.example/embed/1"' in client.get("/about").text


@pytest.mark.parametrize("path", ["/about.css", "/og.png", "/favicon.svg", "/robots.txt"])
def test_assets_are_served(client, path):
    assert client.get(path).status_code == 200


def test_security_headers(client):
    headers = client.get("/about").headers
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "no-referrer"
    assert "default-src 'self'" in headers["content-security-policy"]


def test_unknown_pages_get_html_and_the_api_keeps_json(client):
    missing = client.get("/nope")
    assert missing.status_code == 404 and "<h1>" in missing.text
    api = client.get("/api/nope")
    assert api.status_code == 404 and api.json() == {"detail": "Not Found"}
    assert client.get("/api/cases").status_code == 401


@pytest.mark.parametrize("method", ["GET", "HEAD"])
def test_root_redirects_to_about(client, method):
    response = client.request(method, "/", follow_redirects=False)
    assert response.status_code == 307 and response.headers["location"] == "/about"


def test_each_refusal_on_the_landing_page_is_one_the_engine_made(client):
    conn = connect(client.db_path)
    for case, _inv, _buyer, _amt, _what, _state, _step, _ev, card, rule, _instead in CASES:
        refused = {r[0] for r in conn.execute(
            "SELECT rule_id FROM decisions WHERE case_id = ? AND allowed = 0", (case,))}
        assert rule in refused, (case, rule, refused)
        raised = {r[0] for r in conn.execute("SELECT kind FROM cards WHERE case_id = ?", (case,))}
        assert card[0] in raised, (case, card[0], raised)
    text = client.get("/about").text
    assert all(f'id="case-{case}"' in text for case, *_ in CASES)
    assert client.get("/bricolage.woff2").status_code == 200


def test_about_sections_follow_the_spec_order_and_show_the_two_parts_proof(client):
    import re
    text = client.get("/about").text
    ids = re.findall(r'<section[^>]*id="([a-z-]+)"', text)
    assert [i for i in ids if i in ("principle", "cases", "two-parts", "results", "rules")] == \
        ["principle", "cases", "two-parts", "results", "rules"]
    assert text.index("The problem") < text.index('id="principle"')
    assert text.count("Date: unresolved") == 2 and "₹23,305" in text and "Buyer confirmed: <strong>no</strong>" in text
