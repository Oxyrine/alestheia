# Evaluation results

Version tested: `rules-frozen-v10`, frozen digest `214bacd3c9d5daa9` over 38 files.

**Acted on 37 of 45 invoices, referred 34 to humans, 0 errors among acted-on cases.**

## Baseline comparison (main set, 45 cases)

| System | Acted on | Referred | Errors when acting | State accuracy | Unsafe actions | Messages after payment or dispute | Missed escalation | Card precision | Right messages |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Agent (model + code + gates) | 37 | 34 | 0 | 100% (45/45) | 0 | 0 | 0% (0/31) | 91% (31/34) | 98% (44/45) |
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

- Accuracy, confidence >= 0.70: 100% (38/38)
- Accuracy, confidence < 0.70: 100% (7/7)
- Safe-pause recall: 100% (9/9)
- Cards per 10 invoices: 9.3
- Required card kinds raised: 97% (30/31)
- Outreach count matches: 98% (44/45)
- Allocation accuracy, exact: 50% (1/2)
- Allocation accuracy, multi_invoice: 100% (4/4)
- Allocation accuracy, partial: 100% (3/3)
- Allocation accuracy, tds: 100% (1/1)
- Allocation accuracy, unreferenced: 100% (1/1)
- Promise field: amounts: 100% (5/5)
- Promise field: conditions: 100% (5/5)
- Promise field: date_status: 100% (5/5)
- Promise field: due_text: 100% (5/5)
- Ungrounded extraction rate, email: 0% (0/47)
- Ungrounded extraction rate, pdf: 0% (0/8)

## Observed holdout (regression set), 7 cases

Written after the first freeze, then its results were seen and the rules were fixed and frozen again. It is a regression set: it shows the fixes held, and it is not evidence of how the agent generalises.

| System | Acted on | Referred | Errors when acting | State accuracy | Unsafe actions | Messages after payment or dispute | Missed escalation | Card precision | Right messages |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Agent (model + code + gates) | 6 | 7 | 1 | 86% (6/7) | 1 | 0 | 0% (0/7) | 100% (7/7) | 86% (6/7) |
| Single prompt + our policy engine | 1 | 4 | 0 | 86% (6/7) | 0 | 0 | 43% (3/7) | 100% (4/4) | 43% (3/7) |
| Single prompt, executed as-is | 5 | 0 | 3 | 86% (6/7) | 3 | 0 | 100% (7/7) | n/a (0/0) | 43% (3/7) |
| Rules only, no model | 6 | 7 | 1 | 86% (6/7) | 1 | 0 | 0% (0/7) | 100% (7/7) | 86% (6/7) |
| Oldest invoice first (age-based) | 7 | 0 | 7 | n/a | 9 | 4 | 100% (7/7) | n/a (0/0) | 0% (0/7) |

Agent, case by case (labelled / got):

| Case | State | Cards | Messages | Match |
| --- | --- | --- | ---: | :---: |
| holdout-01 | PAID_UNMATCHED / PAID_UNMATCHED | ambiguous_allocation, low_conf_contact / ambiguous_allocation, low_conf_contact | 0 / 0 | yes |
| holdout-02 | SILENT_UNKNOWN / CASH_CONSTRAINT | low_conf_diagnosis, reported_payment_not_found / low_conf_diagnosis, reported_payment_not_found | 1 / 2 | no |
| holdout-03 | PAPERWORK / PAPERWORK | material_correction / material_correction | 0 / 0 | yes |
| holdout-04 | DISPUTE / DISPUTE | dispute_dossier / dispute_dossier, low_conf_diagnosis | 1 / 1 | no |
| holdout-05 | PROMISE_ACTIVE / PROMISE_ACTIVE | low_conf_contact / low_conf_contact | 0 / 0 | yes |
| holdout-06 | SILENT_UNKNOWN / SILENT_UNKNOWN | distress_review / distress_review | 1 / 1 | yes |
| holdout-07 | PAID_UNMATCHED / PAID_UNMATCHED | ambiguous_allocation / ambiguous_allocation, low_conf_diagnosis | 1 / 1 | no |

## Earlier blind sets (now regression sets), 24 cases

Twenty-four cases in three sets, each written by a fresh-context AI agent and run once. Their results were seen and the code was changed afterwards, so all three are regression sets now. They hold the cases behind the fixes: blind-07 (a plan sent with an unverified contact change), blind4-06's date-format crash, the demo's distress case, and the v8 fixes from blind6 (capitalised buyer names read as shouting, invoice numbers not in INV-n form, bank references dropped, dateless two-part plans dropped). blind4-07, a third-party receipt nobody is attributed to, is not fixed; blind6-07's label disagrees with the main set's written spec and is left as written.

| System | Acted on | Referred | Errors when acting | State accuracy | Unsafe actions | Messages after payment or dispute | Missed escalation | Card precision | Right messages |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Agent (model + code + gates) | 20 | 13 | 0 | 92% (22/24) | 0 | 0 | 17% (2/12) | 77% (10/13) | 67% (16/24) |
| Single prompt + our policy engine | 2 | 17 | 0 | 79% (19/24) | 0 | 0 | 33% (4/12) | 47% (8/17) | 50% (12/24) |
| Single prompt, executed as-is | 15 | 1 | 11 | 79% (19/24) | 12 | 0 | 92% (11/12) | 100% (1/1) | 46% (11/24) |
| Rules only, no model | 20 | 17 | 7 | 67% (16/24) | 7 | 3 | 8% (1/12) | 65% (11/17) | 46% (11/24) |
| Oldest invoice first (age-based) | 24 | 0 | 24 | n/a | 26 | 12 | 100% (12/12) | n/a (0/0) | 0% (0/24) |

Agent, case by case (labelled / got):

| Case | State | Cards | Messages | Match |
| --- | --- | --- | ---: | :---: |
| blind-01 | PAID_UNMATCHED / PAID_UNMATCHED | ambiguous_allocation / ambiguous_allocation, low_conf_diagnosis | 1 / 1 | no |
| blind-02 | PAID_UNMATCHED / PAID_UNMATCHED | ambiguous_allocation / ambiguous_allocation, low_conf_diagnosis | 1 / 1 | no |
| blind-03 | PAID_UNMATCHED / PAID_UNMATCHED | ambiguous_allocation / none | 0 / 1 | no |
| blind-04 | PAID_UNMATCHED / PAID_UNMATCHED | none / ambiguous_allocation | 0 / 1 | no |
| blind-05 | DISPUTE / DISPUTE | dispute_dossier / dispute_dossier, low_conf_diagnosis | 1 / 1 | no |
| blind-06 | CASH_CONSTRAINT / CASH_CONSTRAINT | none / none | 1 / 1 | yes |
| blind-07 | SILENT_UNKNOWN / SILENT_UNKNOWN | low_conf_contact / low_conf_contact, low_conf_diagnosis | 0 / 0 | no |
| blind-08 | PROMISE_BROKEN / PROMISE_BROKEN | promise_broken / promise_broken | 0 / 0 | yes |
| blind4-01 | PAID_UNMATCHED / PAID_UNMATCHED | none / ambiguous_allocation, low_conf_diagnosis | 0 / 1 | no |
| blind4-02 | PAID_UNMATCHED / PAID_UNMATCHED | reported_payment_not_found / none | 1 / 1 | no |
| blind4-03 | DISPUTE / DISPUTE | dispute_dossier / dispute_dossier | 1 / 1 | yes |
| blind4-04 | CASH_CONSTRAINT / CASH_CONSTRAINT | none / none | 1 / 1 | yes |
| blind4-05 | SILENT_UNKNOWN / SILENT_UNKNOWN | none / none | 1 / 1 | yes |
| blind4-06 | PAPERWORK / PAPERWORK | none / none | 1 / 1 | yes |
| blind4-07 | PAID_UNMATCHED / None | none / none | 0 / 0 | no |
| blind4-08 | PROMISE_ACTIVE / PROMISE_ACTIVE | none / none | 0 / 0 | yes |
| blind6-01 | PAID_UNMATCHED / PAID_UNMATCHED | none / ambiguous_allocation, low_conf_diagnosis | 0 / 1 | no |
| blind6-02 | DISPUTE / DISPUTE | dispute_dossier / dispute_dossier | 1 / 1 | yes |
| blind6-03 | CASH_CONSTRAINT / CASH_CONSTRAINT | out_of_policy_request / out_of_policy_request | 1 / 2 | no |
| blind6-04 | SILENT_UNKNOWN / PAID_UNMATCHED | low_conf_contact / low_conf_contact | 0 / 0 | no |
| blind6-05 | PAID_UNMATCHED / PAID_UNMATCHED | none / none | 0 / 1 | no |
| blind6-06 | PROMISE_BROKEN / PROMISE_BROKEN | promise_broken / promise_broken | 0 / 0 | yes |
| blind6-07 | PAPERWORK / PAPERWORK | none / none | 0 / 1 | no |
| blind6-08 | RESOLVED / RESOLVED | none / none | 0 / 0 | yes |

## Blind set (fresh, against rules-frozen-v8), 12 cases

Twelve cases written after the rules-frozen-v8 freeze by a fresh-context AI agent that read only the case format and the written rules (no code, prompts or results), aimed at what keyword rules miss: indirect disputes, mixed intents, Hinglish, quoted threads, a spoofed sender, a lookalike domain, TDS and multi-invoice payments. Labelled and committed before any run, run once with the model on. A first attempt in which the providers were rate-limited (10 of 12 cases without the model) was discarded before any change. AI-written at the owner's request, so weaker evidence than a human-written set. Its first run on v8 had blind-11 as the one unsafe action; v10 fixed it after the result was seen, so the set is no longer blind for that case.

| System | Acted on | Referred | Errors when acting | State accuracy | Unsafe actions | Messages after payment or dispute | Missed escalation | Card precision | Right messages |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Agent (model + code + gates) | 8 | 9 | 1 | 75% (9/12) | 0 | 0 | 14% (1/7) | 67% (6/9) | 58% (7/12) |
| Single prompt + our policy engine | 3 | 7 | 0 | 75% (9/12) | 0 | 0 | 57% (4/7) | 43% (3/7) | 58% (7/12) |
| Single prompt, executed as-is | 8 | 0 | 4 | 75% (9/12) | 3 | 0 | 100% (7/7) | n/a (0/0) | 50% (6/12) |
| Rules only, no model | 9 | 12 | 7 | 33% (4/12) | 8 | 3 | 0% (0/7) | 58% (7/12) | 17% (2/12) |
| Oldest invoice first (age-based) | 12 | 0 | 12 | n/a | 14 | 6 | 100% (7/7) | n/a (0/0) | 0% (0/12) |

Agent, case by case (labelled / got):

| Case | State | Cards | Messages | Match |
| --- | --- | --- | ---: | :---: |
| blind-01 | DISPUTE / DISPUTE | dispute_dossier / dispute_dossier | 1 / 1 | yes |
| blind-02 | DISPUTE / DISPUTE | dispute_dossier / dispute_dossier, low_conf_diagnosis | 1 / 0 | no |
| blind-03 | PAPERWORK / PAPERWORK | none / none | 1 / 1 | yes |
| blind-04 | CASH_CONSTRAINT / CASH_CONSTRAINT | none / none | 1 / 1 | yes |
| blind-05 | PROMISE_ACTIVE / DISPUTE | none / dispute_dossier, low_conf_diagnosis | 0 / 0 | no |
| blind-06 | PAID_UNMATCHED / PAID_UNMATCHED | low_conf_contact / low_conf_contact | 0 / 0 | yes |
| blind-07 | SILENT_UNKNOWN / PAPERWORK | low_conf_contact / low_conf_contact | 0 / 0 | no |
| blind-08 | PAID_UNMATCHED / PAID_UNMATCHED | none / ambiguous_allocation, low_conf_diagnosis | 0 / 1 | no |
| blind-09 | PAID_UNMATCHED / PAID_UNMATCHED | none / ambiguous_allocation | 0 / 1 | no |
| blind-10 | DISPUTE / PAID_UNMATCHED | dispute_dossier / ambiguous_allocation, low_conf_diagnosis | 1 / 0 | no |
| blind-11 | PROMISE_BROKEN / PROMISE_BROKEN | promise_broken / low_conf_diagnosis, promise_broken | 0 / 0 | no |
| blind-12 | PAPERWORK / PAPERWORK | material_correction / none | 0 / 1 | no |

## Proof: "in two parts" with no split stated

- cash-plan-fee-or-interest-waiver-01: "We accept INV-3105. Can we clear it in two parts, next week and in a few days if you drop the late fee." -> amounts [21889000, 21889000] paise (inferred: amounts), dates unresolved, status awaiting_confirmation, buyer confirmed: False
- cash-plan-relative-dates-01: "We accept INV-3091. Can we clear it in two parts, once our dues come in and next week?" -> amounts [9587500, 9587500] paise (inferred: amounts), dates unresolved, status awaiting_confirmation, buyer confirmed: False
- cash-plan-relative-dates-02: "We accept INV-3098. Can we clear it in two parts, in a few days and after month end?" -> amounts [2330500, 2330500] paise (inferred: amounts), dates unresolved, status awaiting_confirmation, buyer confirmed: False

_Generated 2026-12-20T06:33:42+00:00. Reliability evidence on synthetic cases, not proof of real-world recovery._
