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

- Written by: a fresh-context AI agent (Claude), not a human
- Their part in the rules and prompts: none, never read the code or prompts
- Has seen evaluation results before writing: no
- Date written: 2026-12-03
- Freeze tag the cases were written against: rules-frozen-v3
- Number of cases: 8

AI-written, so weaker evidence than a human-written blind set; not independent of the model family.

Before any run, the repository's maintainer mapped the writer's guessed label names to the engine's vocabulary (state and action names in upper case, intent and card kind names, and the shapes of the `promise` and `queued_reminder` inputs). No label's meaning was changed.

Run record: the first blind run executed without a model (provider keys were not loaded), so it was discarded before
any result was acted on. The second run, with the model on, is the one reported. Results were seen after that; no rule,
prompt or label has been changed since, and none may be, or this set becomes a regression set.

## Second set, `blind4-01` to `blind4-08` (also a regression set now)

- Written by a fresh-context AI agent (Claude) against `rules-frozen-v4`, before any run. Not a human; weaker evidence.
- First run (v4) crashed inside the agent on blind4-06-style input: the model returned a payment date as `02-Dec-2026`
  and `loader.py` assumed ISO. Only the crash was seen, no scores. Fixed (dates in common forms are read; a bad date
  never crashes) and frozen as `rules-frozen-v5`, then run: 7 of 8 states right, 0 unsafe actions.
- The one miss, `blind4-07`: a bank line from a third-party payer, no reference. No buyer is attributed, so no run is
  triggered and no card is raised. The agent is silent about an unallocated receipt. Not fixed; reported as a remaining
  error.
- While preparing the judge build, the demo's distress case (K-1089) turned out to be misread with the model on
  (a September reply was read as a plan for an October invoice). That fix is `rules-frozen-v6`. Because the code
  changed after these results were seen, this set is a regression set from here, and a third blind set was written
  against v6.

## Third set, `blind6-01` to `blind6-08` (a regression set from rules-frozen-v8)

- Written by a fresh-context AI agent (Claude) against `rules-frozen-v6`, labelled before any run, run once on v7:
  7 of 8 states right, 0 unsafe actions, 2 of 8 fully right. Moved here (ids renamed from `blind-0n`, labels unchanged)
  because the code was then changed in response to its results.
- Fixes made from it (`rules-frozen-v8`): the tone check read a buyer name spelled in capitals as shouting and refused
  the reply (blind6-01, blind6-02); invoice numbers in formats other than `INV-n` were not found, so mail citing
  `DE/2026/2207` was never filed (blind6-04); bank lines lost their reference column, so a buyer-link report giving the
  UTR the bank shows could not settle the invoice (blind6-05); a two-part plan with no dates was dropped as ungrounded
  (blind6-03).
- Left as is, because its label disagrees with the main set's written spec: blind6-07 (the buyer asks for a signed
  delivery challan; the main template `paper-delivery-proof` labels a `request_missing_item` reply, this label expects
  none).
