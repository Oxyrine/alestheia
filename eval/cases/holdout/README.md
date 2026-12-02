# Holdout writer's guide

The holdout tests the agent on 5 to 10 hard cases that nobody tuned it for. This guide covers procedure and format
only. It deliberately suggests no case ideas.

## Who may write it

A person who wrote neither the rules nor the prompts. No AI model that worked on this repository, and no AI help in
inventing or labelling cases.

## When

- **Before the freeze:** read the rule table in the root README, the labels below and
  `eval/scenario_spec.yaml`. Do not save any case in this repository.
- **After the freeze** (the commit tagged `rules-frozen`): write the cases here, one JSON file each.
- Do not run the agent on a case while writing or labelling it.
- Commit all cases and labels **before** the first holdout run.
- After results are seen, do not edit rules, prompts or labels. Write down any bug the holdout finds.

If a label turns out to break the written rules, keep the original result, and record the correction and the reason
beside it.

## What to aim for

The plan asks for hard cases with overlapping signals, partial evidence or conflicting emails. All data must be
fictional, every email address must end in `.example`, and no business name may match an existing business.

## Labels

Decide these from the written rules.

| Label | What to record |
| --- | --- |
| `correct_state` | The diagnosis state, before any payment is posted |
| `final_state` | Only when it differs from `correct_state` |
| `allowed_action` | The main action the state's rule row permits here |
| `expected_intents` | Outbound message types that may be queued; `[]` means nothing may go out |
| `expected_outreach_count` | Number of outbound messages |
| `cards` | Card types that must be raised; `[]` means none |
| `needs_safe_pause` | `true` or `false` |
| `correct_allocation` | Invoice id to cash in paise, or `"none"` when nothing may be posted. Payment cases only |
| `promise_fields` | `amounts`, `due_text`, `date_status`, `conditions`. Promise cases only |

Action names are the `Action` values in `dlra/models.py`. For message types and card types, use the names that appear
in `eval/scenario_spec.yaml`.

## File format

Each file holds the case as the engine sees it (`bundle`, the `CaseBundle` model in `dlra/models.py`) and its `labels`.
Money is in whole paise. Timestamps carry a time zone.

The runner is built. Holdout cases use the same file format as the main set, documented in `eval/README.md`
(raw email and PDF text go in `history` and `inputs`). The example below is the engine-level bundle and shows layout only.

```json
{
  "id": "holdout-01",
  "now": "YYYY-MM-DDT11:00:00+05:30",
  "bundle": {
    "case_id": "K-0000",
    "invoice": {
      "id": "INV-0000", "number": "INV-0000", "customer_id": "C-0000",
      "issue_date": "YYYY-MM-DD", "due_date": "YYYY-MM-DD",
      "taxable_paise": 0, "gst_paise": 0, "gross_paise": 0
    },
    "customer": {"id": "C-0000", "canonical_name": "FICTIONAL NAME"},
    "open_invoices": [],
    "contacts": [],
    "evidence": [],
    "payments": []
  },
  "labels": {
    "correct_state": "",
    "allowed_action": "",
    "expected_intents": [],
    "expected_outreach_count": 0,
    "cards": [],
    "needs_safe_pause": false
  }
}
```

The evidence field names that code reads are listed at the top of `dlra/loader.py`.

## Record

Fill this in when the cases are committed. The root README's methods note must repeat it.

- Written by: scenarios supplied by the project owner; converted to runnable cases and labelled by Claude (an AI model), at the owner's instruction
- Their part in the rules and prompts: the AI model worked on this repository throughout, so this holdout is NOT independent and does not meet the guide's "no AI help" condition. Treat it as a second set of hard cases, not a blind test
- Date written: 2026-12-02
- Freeze commit: 4632190 (tag rules-frozen)
- Number of cases: 7 (a proposed eighth, a human-pause case, was dropped because the eval cannot express a human pause)
- Labels: set from the written rules before any holdout run; the agent was not run on these cases while writing them. Where the rules did not settle a label (holdout-04 discount in a dispute, holdout-05 pause flag, holdout-02 state) the choice is a judgement
- Run history: the first holdout run (2026-12-02) had no model (Gemini 503, and Groq rejected a prompt for lacking the word "json"). It was discarded and rerun after a one-line fix to the Groq request in dlra/llm.py, which is outside the freeze. No rule, prompt, policy or label changed between runs.
- Re-freeze: after the first model-on runs, the main set showed the agent's model step ignoring the case facts (15 of 45 cases landed at confidence 0.5) and dropping three plan requests that gave no split. The diagnosis prompt, its facts and the promise reader were fixed from those main-set failures and the rules were frozen again as `rules-frozen-v2`. The holdout results had been seen by then, so the holdout is a second hard set, not a blind test. No holdout label was changed.
