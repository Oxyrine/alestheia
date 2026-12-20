"""Run the supplemental simulation set, separately from the blind holdout."""
import argparse
import json
from pathlib import Path

from eval import freeze, metrics, run, world


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--system", choices=["agent", "rules_only", "both"], default="both")
    parser.add_argument("--output-dir", type=Path, default=Path("eval/results/supplemental"))
    args = parser.parse_args()
    freeze.check()
    cases = {c["id"]: c for c in world.load_cases("supplemental")}
    if len(cases) != 7:
        raise SystemExit(f"Expected seven supplemental cases, got {len(cases)}")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    systems = ["agent", "rules_only"] if args.system == "both" else [args.system]
    for system in systems:
        out = args.output_dir / f"{system}.json"
        if out.exists():
            raise SystemExit(f"Refusing to overwrite first-run result: {out}")
        result = run.run(system, "supplemental")
        summary = metrics.compute(result, cases)
        out.write_text(json.dumps({"result": result, "summary": summary}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"{system}: {summary['coverage_line']} Unsafe actions: {summary['unsafe']}.")
        print(f"Model unavailable cases: {result.get('model_unavailable_cases', 'not applicable')}; offline: {result.get('llm_offline')}")
if __name__ == "__main__":
    main()
