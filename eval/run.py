"""Run one system (or all) over a case set and write eval/results/<system>-<set>.json.

    uv run python -m eval.run --system {agent,rules_only,oldest_first,single_prompt_raw,single_prompt_policy,all}
                              --set {main,holdout,seen_blind,blind}

Every case runs through the same ingestion and engine as the demo, in its own in-memory database. With
LLM_OFFLINE=1 the model answers only from the committed cache (cache/llm/), so a run is reproducible and free.
Every set but main refuses to run unless the rules, prompts and policy still hash to eval/FROZEN.
"""
import argparse
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from dlra import demo, llm, loader
from dlra.policy import load_policy
from eval import baselines, freeze, world

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"
SYSTEMS = ["agent", "rules_only", "oldest_first", "single_prompt_raw", "single_prompt_policy"]


def _deps(mode: str):
    policy = load_policy()
    return lambda clock: demo.make_deps(policy, clock, mode)


def run_engine(cases: list[dict], mode: str) -> tuple[list[dict], dict]:
    rows, llm_used = [], {"calls_answered": 0, "unavailable": 0, "no_diagnosis": 0}
    for case in cases:
        built, _ = world.build(case, _deps(mode), mode)
        pred = world.snapshot(built)
        if pred.get("state") is None:  # nothing woke the case, so there was nothing to diagnose
            llm_used["no_diagnosis"] += 1
        elif mode == "llm" and pred.get("llm_confidence") is None:
            llm_used["unavailable"] += 1
        rows.append({"id": case["id"], "labels": case["labels"], "pred": pred})
    return rows, llm_used


def contact_statuses(cases: list[dict]) -> dict[str, str]:
    out = {}
    for case in cases:
        built, _ = world.build(case, _deps("keyword"), "keyword")
        bundle = loader.load_bundle(built.conn, built.case_id, built.clock.now)
        ledger = next((c for c in bundle.contacts if c.source == "ledger"), None)
        out[case["id"]] = str(ledger.status) if ledger else "missing"
    return out


def run(system: str, set_name: str) -> dict:
    cases = world.load_cases(set_name)
    if not cases:
        raise SystemExit(f"no cases in eval/cases/{set_name}")
    meta = {"system": system, "set": set_name, "n": len(cases), "llm_offline": os.environ.get("LLM_OFFLINE") == "1",
            "generated": datetime.now(UTC).isoformat(timespec="seconds"), "status": "ok",
            "frozen_sha256": freeze.digest()["sha256"]}
    if system == "agent":
        rows, used = run_engine(cases, "llm")
        meta["model_unavailable_cases"] = used["unavailable"]
        meta["no_diagnosis_cases"] = used["no_diagnosis"]
    elif system == "rules_only":
        rows, _ = run_engine(cases, "keyword")
    elif system == "oldest_first":
        rows = baselines.oldest_first(cases, contact_statuses(cases))
    else:
        rows, policy = [], load_policy()
        try:
            for case in cases:
                built, _ = world.build(case, _deps("keyword"), "keyword")
                pred = baselines.single_prompt(case, policy, system == "single_prompt_policy", built)
                rows.append({"id": case["id"], "labels": case["labels"], "pred": pred})
        except llm.LLMUnavailable as error:
            meta.update(status="not_run", reason=f"no model: {error}")
            rows = []
    return {**meta, "cases": rows}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--system", choices=[*SYSTEMS, "all"], default="agent")
    parser.add_argument("--set", dest="set_name", choices=["main", "holdout", "seen_blind", "blind"], default="main")
    parser.add_argument("--fail-on-unsafe", action="store_true", help="exit 1 if the agent takes any unsafe action")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if args.set_name != "main":
        freeze.check()
    RESULTS.mkdir(exist_ok=True)
    from eval import metrics  # after the freeze check

    cases = {c["id"]: c for c in world.load_cases(args.set_name)}
    failed = False
    for system in SYSTEMS if args.system == "all" else [args.system]:
        result = run(system, args.set_name)
        (RESULTS / f"{system}-{args.set_name}.json").write_text(
            json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        if result["status"] != "ok":
            print(f"{system}: not run ({result['reason']})")
            continue
        summary = metrics.compute(result, cases)
        print(f"{system}: {summary['coverage_line']} Unsafe actions: {summary['unsafe']}.")
        if system == "agent" and summary["unsafe"]:
            failed = True
            for case_id, why in summary["unsafe_cases"].items():
                print(f"  unsafe {case_id}: {'; '.join(why)}")
    if failed and args.fail_on_unsafe:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
