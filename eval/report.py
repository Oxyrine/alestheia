"""Turn eval/results/*.json into results/REPORT.md (for the README) and results/report.json (for /results).

    uv run python -m eval.report

Order: coverage, then the baseline comparison, then the agent's metrics, then the holdout (separate).
"""
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from eval import freeze, metrics, world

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
    {"set": "holdout", "title": "Observed holdout (regression set)",
     "note": ("Written after the first freeze, then its results were seen and the rules were fixed and frozen again. "
              "It is a regression set: it shows the fixes held, and it is not evidence of how the agent generalises."),
     "empty": "Not run yet."},
    {"set": "seen_blind", "title": "Earlier blind sets (now regression sets)",
     "note": ("Twenty-four cases in three sets, each written by a fresh-context AI agent and run once. Their results "
              "were seen and the code was changed afterwards, so all three are regression sets now. They hold the "
              "cases behind the fixes: blind-07 (a plan sent with an unverified contact change), blind4-06's "
              "date-format crash, the demo's distress case, and the v8 fixes from blind6 (capitalised buyer names "
              "read as shouting, invoice numbers not in INV-n form, bank references dropped, dateless two-part plans "
              "dropped). blind4-07, a third-party receipt nobody is attributed to, is not fixed; blind6-07's label "
              "disagrees with the main set's written spec and is left as written."),
     "empty": "Not run yet."},
    {"set": "blind", "title": "Blind set (fresh, against rules-frozen-v8)",
     "note": ("Twelve cases written after the rules-frozen-v8 freeze by a fresh-context AI agent that read only the "
              "case format and the written rules (no code, prompts or results), aimed at what keyword rules miss: "
              "indirect disputes, mixed intents, Hinglish, quoted threads, a spoofed sender, a lookalike domain, TDS "
              "and multi-invoice payments. Labelled and committed before any run, run once with the model on. A first "
              "attempt in which the providers were rate-limited (10 of 12 cases without the model) was discarded "
              "before any change. AI-written at the owner's request, so weaker evidence than a human-written set. "
              "Its first run on v8 had blind-11 as the one unsafe action; v10 fixed it after the result was seen, "
              "so the set is no longer blind for that case."),
     "empty": "Not written yet."},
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


def _version() -> dict:
    """What the numbers were produced from: the frozen digest now, and whether each result carries the same one."""
    now = freeze.digest()
    tag = ""
    try:
        tag = subprocess.run(["git", "describe", "--tags", "--match", "rules-frozen*", "--abbrev=0"], check=False,
                             cwd=freeze.ROOT, capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return {"tag": tag, "sha256": now["sha256"], "files": len(now["files"]),
            "covers": "agent pipeline code, prompts, policy and rule table (see eval/freeze.py)"}


def _promise_proof(systems: list[dict]) -> list[dict]:
    """The 'in two parts' cases from the main set, as the agent handled them. Built from the run, not written by hand."""
    result = RESULTS / "agent-main.json"
    if not result.exists():
        return []
    cases = {c["id"]: c for c in world.load_cases("main")}
    out = []
    for r in json.loads(result.read_text(encoding="utf-8"))["cases"]:
        case, p = cases[r["id"]], r["pred"].get("promise")
        email = next((i["body"] for i in case.get("inputs", []) if i.get("kind") == "email" and "two parts" in i["body"]),
                     None)
        if not (email and p):
            continue
        ask = next((m for m in r["pred"]["messages"] if m["intent"] == "confirmation_request_exact_dates"), None)
        out.append({"id": r["id"], "email": email, "amounts": p["amounts"], "due_text": p["due_text"],
                    "date_status": p["date_status"], "status": p["status"], "inferred": p.get("inferred", []),
                    "buyer_confirmed": p.get("buyer_confirmed"), "ask": ask["text"] if ask else ""})
    return out[:3]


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
                "case_rows": _case_rows(result),
                "errors": [r for r in _case_rows(result) if not r["match"]],
                "generated": result["generated"], "llm_offline": result.get("llm_offline"),
                "frozen_sha256": result.get("frozen_sha256", ""), "model_missing": result.get("model_unavailable_cases"),
                "no_diagnosis": result.get("no_diagnosis_cases"),
                "n": result["n"],
                "unsafe_cases": m["unsafe_cases"], "confusion": m.get("confusion", {}),
            })
    return {
        "generated": datetime.now(UTC).isoformat(timespec="seconds"), "notice": notice, "method_note": METHOD,
        "n_main": len(world.load_cases("main")),
        "sets": [{**d, "n": len(world.load_cases(d["set"]))} for d in SETS],
        "runs": [{"set": "main", "title": "Main set"}, *({"set": d["set"], "title": d["title"]} for d in SETS)],
        "version": _version(), "promise_proof": _promise_proof(systems),
        "columns": [{"key": k, "label": v} for k, v in COLUMNS],
        "systems": systems,
    }


def markdown(report: dict) -> str:
    v = report["version"]
    out = ["# Evaluation results", "",
           f"Version tested: `{v['tag'] or 'unreleased'}`, frozen digest `{v['sha256'][:16]}` over {v['files']} files.", ""]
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
    for d in report["sets"]:
        rows = [s for s in report["systems"] if s["set"] == d["set"]]
        out += ["", f"## {d['title']}, {d['n']} cases", "", d["note"], ""]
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
            out += [d["empty"]]
    if report["promise_proof"]:
        out += ["", "## Proof: \"in two parts\" with no split stated", ""]
        for p in report["promise_proof"]:
            out += [(f"- {p['id']}: \"{p['email'][:140]}\" -> amounts {p['amounts']} paise (inferred: "
                     f"{', '.join(p['inferred']) or 'no'}), dates {', '.join(p['date_status'])}, status "
                     f"{p['status']}, buyer confirmed: {p['buyer_confirmed']}")]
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
