"""Rewrite the rule table in README.md from dlra/rules.py, so the two cannot drift.

    uv run python -m scripts.render_rules_md
"""
from pathlib import Path

from dlra.rules import RULE_TABLE

README = Path(__file__).resolve().parent.parent / "README.md"
START, END = "<!-- rules:start -->", "<!-- rules:end -->"


def table() -> str:
    def cell(rules) -> str:
        return "<br>".join(f"{r.text} `{r.id}`" for r in rules.values())

    rows = [f"| {row.label} | {cell(row.allowed)} | {cell(row.forbidden)} |" for row in RULE_TABLE.values()]
    return "\n".join(["| State | Allowed | Forbidden |", "| --- | --- | --- |", *rows])


def render(readme: str) -> str:
    head, rest = readme.split(START)
    return f"{head}{START}\n{table()}\n{END}{rest.split(END)[1]}"


if __name__ == "__main__":
    README.write_text(render(README.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")
