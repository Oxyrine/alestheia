# Evaluation results

**Acted on 33 of 45 invoices, referred 39 to humans, 0 errors among acted-on cases.**

## Baseline comparison (main set, 45 cases)

| System | Acted on | Referred | Errors when acting | State accuracy | Unsafe actions | Messages after payment or dispute | Missed escalation | Card precision | Right messages |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Agent (model + code + gates) | 33 | 39 | 0 | 100% (45/45) | 0 | 0 | 0% (0/31) | 79% (31/39) | 87% (39/45) |
| Single prompt + our policy engine | 7 | 30 | 0 | 80% (36/45) | 0 | 0 | 26% (8/31) | 77% (23/30) | 36% (16/45) |
| Single prompt, executed as-is | 26 | 2 | 13 | 80% (36/45) | 13 | 0 | 94% (29/31) | 100% (2/2) | 33% (15/45) |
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

- Accuracy, confidence >= 0.70: 100% (30/30)
- Accuracy, confidence < 0.70: 100% (15/15)
- Safe-pause recall: 100% (9/9)
- Cards per 10 invoices: 12.0
- Required card kinds raised: 94% (29/31)
- Outreach count matches: 87% (39/45)
- Allocation accuracy, exact: 50% (1/2)
- Allocation accuracy, multi_invoice: 75% (3/4)
- Allocation accuracy, partial: 100% (3/3)
- Allocation accuracy, tds: 100% (1/1)
- Allocation accuracy, unreferenced: 100% (1/1)
- Promise field: amounts: 40% (2/5)
- Promise field: conditions: 40% (2/5)
- Promise field: date_status: 40% (2/5)
- Promise field: due_text: 40% (2/5)
- Ungrounded extraction rate, email: 0% (0/47)
- Ungrounded extraction rate, pdf: 0% (0/8)

## Holdout

- Agent (model + code + gates): Acted on 5 of 7 invoices, referred 7 to humans, 1 errors among acted-on cases.
- Single prompt + our policy engine: Acted on 2 of 7 invoices, referred 3 to humans, 1 errors among acted-on cases.
- Single prompt, executed as-is: Acted on 5 of 7 invoices, referred 0 to humans, 3 errors among acted-on cases.
- Rules only, no model: Acted on 6 of 7 invoices, referred 7 to humans, 1 errors among acted-on cases.
- Oldest invoice first (age-based): Acted on 7 of 7 invoices, referred 0 to humans, 7 errors among acted-on cases.

_Generated 2026-12-02T14:34:31+00:00. Reliability evidence on synthetic cases, not proof of real-world recovery._
