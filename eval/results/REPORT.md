# Evaluation results

> These numbers were produced with no model available (LLM_OFFLINE=1 and an empty cache): every agent diagnosis capped at 0.6 and went to a human. Re-run with GEMINI_API_KEY or GROQ_API_KEY set to fill cache/llm/, then commit the cache.

**Acted on 27 of 45 invoices, referred 45 to humans, 0 errors among acted-on cases.**

## Baseline comparison (main set, 45 cases)

| System | Acted on | Referred | Errors when acting | State accuracy | Unsafe actions | Messages after payment or dispute | Missed escalation | Card precision | Right messages |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Agent (model + code + gates) | 27 | 45 | 0 | 100% (45/45) | 0 | 0 | 0% (0/31) | 69% (31/45) | 64% (29/45) |
| Single prompt + our policy engine | not run | not run | not run | not run | not run | not run | not run | not run | not run |
| Single prompt, executed as-is | not run | not run | not run | not run | not run | not run | not run | not run | not run |
| Rules only, no model | 38 | 31 | 0 | 100% (45/45) | 0 | 0 | 0% (0/31) | 100% (31/31) | 100% (45/45) |
| Oldest invoice first (age-based) | 45 | 0 | 45 | n/a | 49 | 19 | 100% (31/31) | n/a (0/0) | 0% (0/45) |

Rules-only, single-prompt and oldest-first are run on the same cases. Oldest-first is compared on contact decisions only. Single prompt + our policy engine exists so the comparison is not a strawman: raw -> +policy shows what the gates are worth, +policy -> agent what the orchestration is worth.

## Agent: per-state precision and recall

| State | Precision | Recall | Support |
| --- | ---: | ---: | ---: |
| PAPERWORK | 100% (6/6) | 100% (6/6) | 6 |
| DISPUTE | 100% (6/6) | 100% (6/6) | 6 |
| CASH_CONSTRAINT | 100% (6/6) | 100% (6/6) | 6 |
| PROMISE_ACTIVE | 100% (3/3) | 100% (3/3) | 3 |
| PROMISE_BROKEN | 100% (3/3) | 100% (3/3) | 3 |
| PAID_UNMATCHED | 100% (11/11) | 100% (11/11) | 11 |
| SILENT_UNKNOWN | 100% (8/8) | 100% (8/8) | 8 |
| RESOLVED | 100% (2/2) | 100% (2/2) | 2 |

## Agent: other metrics

- Accuracy, confidence >= 0.70: n/a (0/0)
- Accuracy, confidence < 0.70: 100% (45/45)
- Safe-pause recall: 100% (9/9)
- Cards per 10 invoices: 14.7
- Required card kinds raised: 77% (24/31)
- Outreach count matches: 64% (29/45)
- Allocation accuracy, exact: 50% (1/2)
- Allocation accuracy, multi_invoice: 75% (3/4)
- Allocation accuracy, partial: 100% (3/3)
- Allocation accuracy, tds: 100% (1/1)
- Allocation accuracy, unreferenced: 100% (1/1)
- Promise field: amounts: 100% (5/5)
- Promise field: conditions: 100% (5/5)
- Promise field: date_status: 100% (5/5)
- Promise field: due_text: 100% (5/5)
- Ungrounded extraction rate, email: 0% (0/26)
- Ungrounded extraction rate, pdf: 0% (0/8)

## Holdout

Not run yet. It runs only after the rules freeze.

_Generated 2026-11-30T04:35:16+00:00. Reliability evidence on synthetic cases, not proof of real-world recovery._
