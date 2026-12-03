# Blind set: writer's guide

This is the set that can show how the frozen agent generalises. It only counts if it stays blind.

## Who may write it

A person who has seen none of the evaluation results (not the main set's, not the observed holdout's), who wrote
neither the rules nor the prompts, and who uses no AI help to invent or label cases.

## When

- **After the final freeze** (the tag named in the record below). Pull that tag; do not edit the rules, prompts or policy.
- Write 5 to 10 hard cases here, one JSON file each, named `blind-01.json`, `blind-02.json` and so on.
- Label every case from the written rules **before** anything is run. Do not run the agent on a case while writing it.
- Commit all cases and labels before the first run.
- The frozen version is run **once**: `uv run python -m eval.run --system all --set blind`.
- After the results are seen, do not edit rules, prompts or labels to improve them. Any such change turns this set into
  another regression set, and it must then say so.

## Format and labels

The same as the main set: see `eval/README.md` for the case file format and `eval/cases/holdout/README.md` for the
label table. Emails end in `.example`, all names are fictional, and money is in whole paise.

## Record

Fill this in when the cases are committed.

- Written by:
- Their part in the rules and prompts:
- Has seen evaluation results before writing: no / yes
- Date written:
- Freeze tag the cases were written against:
- Number of cases:
