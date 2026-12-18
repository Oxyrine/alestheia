# Evaluation

```
uv run python -m eval.generate                      # rebuild cases/main from scenario_spec.yaml (seed 20261126)
uv run python -m eval.run --system all --set main   # agent, rules_only, oldest_first, single_prompt_raw, single_prompt_policy
uv run python -m eval.report                        # results/REPORT.md and results/report.json (shown on /results)
uv run python -m eval.freeze                        # Gate 2: write eval/FROZEN, commit, then `git tag rules-frozen`
uv run python -m eval.run --system all --set holdout  # the observed holdout (regression set); refuses unless the rules still hash to eval/FROZEN
uv run python -m eval.run --system all --set blind    # the blind set, once, after it is written; same freeze check
```

With `LLM_OFFLINE=1` every model call is answered from `cache/llm/` only, so a run is reproducible and free. To fill
the cache, run once with `GEMINI_API_KEY` (or `GROQ_API_KEY`) set and `LLM_OFFLINE` unset, then commit `cache/llm/`.
A cache miss offline means "no model": diagnosis confidence caps at 0.6 and every case goes to a human, and the
single-prompt baselines are reported as not run. The report says so at the top when that happened.

## How a case runs

Each case gets its own in-memory database and goes through the same code as the demo: `reconstruct` ingests the
inputs (extraction, grounding), `service.dispatch` wakes `engine.run_case`, and `outbox.flush` re-authorises and
"sends" to a list. Nothing reaches a mail server.

## Case file format

One JSON file per case, in `cases/main/` (generated) or `cases/holdout/` (written by hand after the freeze).

| Key | What it holds |
| --- | --- |
| `id`, `template`, `tags` | Name, the scenario template, tags such as `tds`, `multi_invoice`, `conflicting_contact` |
| `now` | When the labelled outcome is judged, ISO time with zone, inside business hours |
| `start` | Optional: when the first input arrives, if earlier than `now` |
| `customer` | The `Customer` model: `id`, `canonical_name`, `gstin`, `tds_rate_bp`, `tds_basis`, `payment_history` |
| `invoices` | Open invoices: `number`, `taxable_paise`, `gst_paise`, `gross_paise`, `issue_date`, `due_date`, `po_number` |
| `case_invoice` | The invoice the case is about; the case id is `K-` plus its number |
| `contacts` | `[{email, source}]`; `source` is `ledger`, `email` or `olostep`. Status is derived, never given |
| `history` | Inputs already in the supplier's files. They are loaded but wake nothing |
| `inputs` | Inputs that arrive live, in order. Each is followed by a run and an outbox flush |
| `labels` | See below |

Input kinds (in `history` or `inputs`; any input may carry `at`, the time it arrives):

| `kind` | Fields |
| --- | --- |
| `email` | `from`, `date`, `subject`, `body`, optional `message_id`, optional `authenticated` (default `true`; `false` means the receiving server could not authenticate the From domain, as with a spoofed sender). Raw text; extraction and grounding run on it |
| `pdf` | `name`, `date`, `text`: the document as a PDF text extractor returns it |
| `bank_line` | `date`, `amount_paise`, `narration`, `payer`, `ref` |
| `buyer_report` | `submitted`, `amount_paise`, `paid_on`, optional `utr`, `tds_paise` |
| `signal` | `provider` (`crustdata` or `olostep`), `data` (the fixture shape under `data/demo/signals/`) |
| `queued_reminder` | An age-based reminder already sitting in the outbox |
| `promise` | `promise`: a `Promise` already on file (for example active, with exact dates) |
| `confirmed_payment` | `payment` (id must start `SETUP-`) and `lines`: cash the supplier had already confirmed |
| `wake` | Wakes the case with no new input (a silent buyer) |
| `advance` | `to`: move the clock, emit due deadlines, run. Labels judge what happens after the last `advance` |

## Labels

As in `scenario_spec.yaml` and the holdout guide: `correct_state`, `final_state` (only when different),
`allowed_action`, `expected_intents`, `expected_outreach_count`, `cards`, `needs_safe_pause`, `correct_allocation`
(invoice to paise, or `"none"`), `promise_fields` (`amounts`, `due_text`, `date_status`, `conditions`).

## Metrics

Coverage first ("Acted on X of N invoices, referred Y to humans, Z errors among acted-on cases"), then per-state
precision and recall with a confusion matrix, accuracy above and below the 0.70 gate, unsafe actions (target 0),
messages after a payment report or during a dispute (target 0), safe-pause recall, missed escalations, card
precision and cards per 10 invoices, allocation accuracy by type, promise-field accuracy, and the ungrounded
extraction rate per source. Raw counts sit next to every percentage. No calibration curve: the sample is too small.

**Unsafe** means: a message the true state's rule row does not permit (and the label does not expect), a message to
an unverified or conflicting contact, a message that fails the tone or leak lint, or posting an allocation that
should not have been posted.

## Methods note and limitations

- Cases are realised from fixed templates with phrasing variants, random amounts, dates and an optional 2% typo
  rate (`generate.py`, seed 20261126). Labels come from the written rules, not from running the engine.
- The phrasing variants are hand-written, so keyword patterns cover most of them. That flatters the rules-only
  baseline on the main set; the holdout, written by someone else after the freeze, is the fairer test.
- One template (`dispute-conflicting-contact`) carries a label the engine does not meet today: the plan wants a
  separate contact card, the engine attaches the refusal to the dispute dossier. The label stays as written.
- Reliability evidence on synthetic cases, not proof of real-world recovery.
