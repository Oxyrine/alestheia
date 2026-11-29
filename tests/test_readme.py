from scripts.render_rules_md import README, render


def test_readme_rule_table_matches_rules_py():
    text = README.read_text(encoding="utf-8")
    assert render(text) == text, "run: uv run python -m scripts.render_rules_md"
