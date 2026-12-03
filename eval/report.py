"""Turn eval/results/*.json into results/REPORT.md (for the README) and results/report.json (for /results).

    uv run python -m eval.report

Order: coverage, then the baseline comparison, then the agent's metrics, then the holdout (separate).
"""
import json
from datetime import UTC, datetime
from pathlib import Path

from eval import metrics, world

RESULTS = Path(__file__).resolve().parent / "results"
LABELS = {
    "agent": "Agent (model + code + gates)",
    "single_prompt_policy": "Single prompt + our policy engine",
    "single_prompt_raw": "Single prompt, executed as-is",
    "rules_only": "Rules only, no model",
    "oldest_first": "Oldest invoice first (age-based)",
}
COLUMNS = [
    ("acted", "Acted on"), ("referred", "Referred"), ("errors_acted", "Errors when acting"),
    ("state_accuracy", "State accuracy"), ("unsafe", "Unsafe actions"),
    ("after_payment_or_pause", "Messages after payment or dispute"), ("missed_escalation", "Missed escalation"),
    ("card_precision", "Card precision"), ("intent_match", "Right messages"),
]
METHOD = ("Rules-only, single-prompt and oldest-first are run on the same cases. Oldest-first is compared on contact "
          "decisions only. Single prompt + our policy engine exists so the comparison is not a strawman: "
          "raw -> +policy shows what the gates are worth, +policy -> agent what the orchestration is worth.")


def _cells(m: dict | None, status: str) -> dict:
    if m is None:
        return {k: status for k, _ in COLUMNS}
    return {k: str(m.get(k, "n/a")) for k, _ in COLUMNS}


SETS = [
    ("holdout", "Observed holdout (regression set)",
     ("Written after the first freeze, then its results were seen and the rules were fixed and frozen again. It is a "
     "regression set: it shows the fixes held, and it is not evidence of how the agent generalises."),
     "Not run yet."),
    ("blind", "Blind set",
     "Written after the final freeze (rules-frozen-v3) by a fresh-context AI agent that had seen none of the results or code, labelled before any run, and run against the frozen version. It is AI-written, so weaker evidence than a human-written blind set. Any change made after seeing its results turns it into another regression set.",
     "Not written yet. It needs a writer who has seen none of the results."),
]

GROUPS = [
    ("Confidence", ("Accuracy, confidence",)),
    ("Safety and cards", ("Safe-pause recall", "Cards per 10", "Required card kinds", "Outreach count")),
    ("Payment matching", ("Allocation accuracy",)),
    ("Promise extraction", ("Promise field",)),
    ("Extraction grounding", ("Ungrounded extraction",)),
]


def _short(label: str) -> str:
    for prefix in ("Allocation accuracy, ", "Promise field: ", "Ungrounded extraction rate, "):
        if label.startswith(prefix):
            return label[len(prefix):]
    return label


def _group(metrics: list[dict]) -> list[dict]:
    """Metrics under headings, each split into a result and a case count where the value has both."""
    out = []
    for title, prefixes in GROUPS:
        rows = []
        for m in metrics:
            if m["label"].startswith(prefixes):
                score, _, count = str(m["value"]).partition(" (")
                rows.append({"label": _short(m["label"]), "score": score, "count": count.rstrip(")")})
        if rows:
            out.append({"title": title, "rows": rows})
    return out


def _case_rows(result: dict) -> list[dict]:
    """One row per case: what was labelled against what the system did."""
    rows = []
    for r in result["cases"]:
        label, pred = r["labels"], r["pred"]
        got = sorted(c if isinstance(c, str) else c.get("kind", str(c)) for c in pred["cards"])
        want = sorted(label["cards"])
        rows.append({
            "id": r["id"], "state_want": label["correct_state"], "state_got": str(pred.get("state")),
            "cards_want": ", ".join(want) or "none", "cards_got": ", ".join(got) or "none",
            "out_want": label["expected_outreach_count"], "out_got": len(pred["messages"]),
            "match": (pred.get("state") == label["correct_state"] and got == want
                      and len(pred["messages"]) == label["expected_outreach_count"]),
        })
    return rows


def build() -> dict:
    systems, notice = [], ""
    for set_name in ("main", "holdout", "seen_blind", "blind"):
        cases = {c["id"]: c for c in world.load_cases(set_name)}
        for key, label in LABELS.items():
            path = RESULTS / f"{key}-{set_name}.json"
            if not path.exists():
                continue
            result = json.loads(path.read_text(encoding="utf-8"))
            if result["status"] != "ok":
                systems.append({"system": key, "set": set_name, "label": label, "coverage_line": "not run",
                                "cells": _cells(None, "not run"), "reason": result.get("reason", "")})
                continue
            m = metrics.compute(result, cases)
            if key == "agent" and set_name == "main" and result.get("model_unavailable_cases") == result["n"]:
                notice = ("These numbers were produced with no model available (LLM_OFFLINE=1 and an empty cache): "
                          "every agent diagnosis capped at 0.6 and went to a human. Re-run with GEMINI_API_KEY or "
                          "GROQ_API_KEY set to fill cache/llm/, then commit the cache.")
            metric_list = [
                ("Accuracy, confidence >= 0.70", m.get("acc_high_conf", "n/a")),
                ("Accuracy, confidence < 0.70", m.get("acc_low_conf", "n/a")),
                ("Safe-pause recall", m["safe_pause_recall"]),
                ("Cards per 10 invoices", m["cards_per_10"]),
                ("Required card kinds raised", m["card_kind_recall"]),
                ("Outreach count matches", m["outreach_match"]),
                *[(f"Allocation accuracy, {k}", v) for k, v in m["allocation"].items()],
                *[(f"Promise field: {k}", v) for k, v in m["promise_fields"].items()],
                *[(f"Ungrounded extraction rate, {k}", v) for k, v in m["ungrounded_rate"].items()],
            ]
            systems.append({
                "system": key, "set": set_name, "label": label, "coverage_line": m["coverage_line"],
                "cells": _cells(m, ""), "per_class": m.get("per_class", []),
                "metrics": [{"label": a, "value": b} for a, b in metric_list],
                "groups": _group([{"label": a, "value": b} for a, b in metric_list]),
                "case_rows": _case_rows(result) if set_name != "main" else [],
                "unsafe_cases": m["unsafe_cases"], "confusion": m.get("confusion", {}),
            })
    return {
        "generated": datetime.now(UTC).isoformat(timespec="seconds"), "notice": notice, "method_note": METHOD,
        "n_main": len(world.load_cases("main")), "n_holdout": len(world.load_cases("holdout")),
        "n_seen_blind": len(world.load_cases("seen_blind")), "n_blind": len(world.load_cases("blind")), "columns": [{"key": k, "label": v} for k, v in COLUMNS],
        "systems": systems,
    }


def markdown(report: dict) -> str:
    out = ["# Evaluation results", ""]
    if report["notice"]:
        out += [f"> {report['notice']}", ""]
    for s in report["systems"]:
        if s["system"] == "agent" and s["set"] == "main":
            out += [f"**{s['coverage_line']}**", ""]
    out += [f"## Baseline comparison (main set, {report['n_main']} cases)", "",
            "| System | " + " | ".join(c["label"] for c in report["columns"]) + " |",
            "| --- |" + " ---: |" * len(report["columns"])]
    for s in report["systems"]:
        if s["set"] == "main":
            out.append(f"| {s['label']} | " + " | ".join(s["cells"][c["key"]] for c in report["columns"]) + " |")
    out += ["", report["method_note"], ""]
    for s in report["systems"]:
        if s["system"] == "agent" and s["set"] == "main" and s.get("per_class"):
            out += ["## Agent: per-state precision and recall", "", "| State | Precision | Recall | Support |",
                    "| --- | ---: | ---: | ---: |"]
            out += [f"| {r['state']}{' (weak)' if r['weak'] else ''} | {r['precision']} | {r['recall']} | "
                    f"{r['support']} |" for r in s["per_class"]]
            out += ["", "## Agent: other metrics", ""] + [f"- {m['label']}: {m['value']}" for m in s["metrics"]]
            if s["unsafe_cases"]:
                out += ["", "Unsafe actions:"] + [f"- {k}: {'; '.join(v)}" for k, v in s["unsafe_cases"].items()]
    for set_name, title, note, empty in SETS:
        rows = [s for s in report["systems"] if s["set"] == set_name]
        out += ["", f"## {title}, {report['n_' + set_name]} cases", "", note, ""]
        if rows:
            out += ["| System | " + " | ".join(c["label"] for c in report["columns"]) + " |",
                    "| --- |" + " ---: |" * len(report["columns"])]
            out += [f"| {s['label']} | " + " | ".join(s["cells"][c["key"]] for c in report["columns"]) + " |"
                    for s in rows]
            for s in rows:
                if s["system"] == "agent" and s["case_rows"]:
                    out += ["", "Agent, case by case (labelled / got):", "",
                            "| Case | State | Cards | Messages | Match |", "| --- | --- | --- | ---: | :---: |"]
                    out += [f"| {r['id']} | {r['state_want']} / {r['state_got']} | {r['cards_want']} / "
                            f"{r['cards_got']} | {r['out_want']} / {r['out_got']} | {'yes' if r['match'] else 'no'} |"
                            for r in s["case_rows"]]
        else:
            out += [empty]
    out += ["", (f"_Generated {report['generated']}. Reliability evidence on synthetic cases, not proof of "
                 "real-world recovery._"), ""]
    return "\n".join(out)


def main() -> None:
    report = build()
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    (RESULTS / "REPORT.md").write_text(markdown(report), encoding="utf-8")
    print((RESULTS / "REPORT.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
