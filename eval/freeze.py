"""The rules freeze. Gate 2 writes eval/FROZEN; the holdout run refuses if anything it covers has changed.

    uv run python -m eval.freeze            # write eval/FROZEN, then tag the commit rules-frozen
    uv run python -m eval.freeze --check    # exit 1 if the hash differs
"""
import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FROZEN = ROOT / "eval" / "FROZEN"
COVERED = [  # the whole agent pipeline, prompts and policy; not the web pages or the eval harness
    *(f"dlra/{n}.py" for n in ("diagnose", "draft", "engine", "events", "extract", "gates", "llm", "loader", "models",
                               "outbox", "policy", "promises", "reconcile", "reconstruct", "rules", "scheduler",
                               "service")),
    "dlra/schema.sql", "dlra/integrations", "config/policy.yaml", "dlra/prompts",
]


def files() -> list[Path]:
    out = []
    for item in COVERED:
        path = ROOT / item
        out += sorted(p for p in path.rglob("*") if p.is_file() and "__pycache__" not in p.parts) if path.is_dir() else [path]
    return out


def digest() -> dict:
    per_file = {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                for p in files()}
    whole = hashlib.sha256(json.dumps(per_file, sort_keys=True).encode()).hexdigest()
    return {"sha256": whole, "files": per_file}


def check() -> None:
    if not FROZEN.exists():
        raise SystemExit("eval/FROZEN does not exist: the rules are not frozen, so the holdout may not run")
    frozen = json.loads(FROZEN.read_text(encoding="utf-8"))
    now = digest()
    if frozen["sha256"] != now["sha256"]:
        changed = sorted(k for k in {*frozen["files"], *now["files"]}
                         if frozen["files"].get(k) != now["files"].get(k))
        raise SystemExit(f"rules, prompts or policy changed since the freeze: {', '.join(changed)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true")
    if parser.parse_args().check:
        check()
        print("unchanged since the freeze")
        return
    FROZEN.write_text(json.dumps(digest(), indent=1) + "\n", encoding="utf-8")
    print(f"wrote {FROZEN.relative_to(ROOT)}; now commit it and run: git tag rules-frozen")


if __name__ == "__main__":
    main()
