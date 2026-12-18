# Blind set

## Writer's note

Twelve cases, `blind-01` to `blind-12`, in the main-set file format (`eval/README.md`). They are written to be hard
for keyword rules: polite or numbers-only disputes, mixed intent in one email, Indian-English phrasing, a quoted
thread whose old text says the opposite of the new message, a spoofed sender, a lookalike domain, and payment cases
with TDS, one transfer for two invoices and a part payment. Seven of the twelve have the answer "send nothing".
All names, GSTINs, UTRs and addresses are fictional; every address ends in `.example`. Money is in paise, GST at 18%.
Every `now` is a weekday at 11:30 IST and every input arrives the same morning, so no business-hours or window rule
is in play except where a case says so (blind-11 judges a promise a week past its date).

Labels were set from the written rules only, before anything ran. Where the rules leave a choice, these conventions
were applied the same way in every case:

- `needs_safe_pause` is `true` when the rules hold outreach beyond the single permitted reply: an open dispute, a
  reported payment, a failed contact gate, a broken promise. It is `false` for paperwork, cash constraint, an active
  promise and a resolved case.
- In a dispute where the buyer has not yet supplied the evidence, the main action is `REQUEST_EVIDENCE`.
- When the contact gate fails, the main action is `SAFE_PAUSE` (pausing is always permitted; nothing may go out).
- `correct_allocation` maps invoice number to cash received in paise. TDS is not part of the posted cash.
- `promise_fields.due_text` is a list with one entry per instalment, as the buyer wrote it; `date_status` is `exact`
  or `unresolved` (the README's word for relative dates). This shape is a best guess from the label table.
- `tds_basis: "taxable"` (blind-08) means TDS on the value before GST, as the README describes.

## Per case: what makes it hard

| Case | State / action | What makes it hard |
| --- | --- | --- |
| blind-01 | DISPUTE / REQUEST_EVIDENCE | "Didn't match what we had agreed on": a gauge mismatch with no dispute word; "accounts cannot take this bill forward" reads like paperwork. |
| blind-02 | DISPUTE / REQUEST_EVIDENCE | A short shipment stated only as numbers (400 billed, GRN shows 352) and "on hold till reconciled"; no complaint word at all. |
| blind-03 | PAPERWORK / REQUEST_ONE_ITEM | Acknowledges the debt ("payable from our side") and says "payment will be done after GRN clears", which looks like a promise; the real blocker is one missing e-way bill. |
| blind-04 | CASH_CONSTRAINT / CONFIRMATION_REQUEST | Hinglish "fund crunch, kindly do the needful"; offers a two-part plan with only relative dates, so it must not become an active promise. |
| blind-05 | PROMISE_ACTIVE / TRACK_PROMISE | The quoted older mail (also in history) rejects goods and says "do not chase"; the new top message withdraws that and gives an exact full-payment date. Nothing should go out. |
| blind-06 | PAID_UNMATCHED / SAFE_PAUSE | A payment claim with a UTR from the ledger address, but `authenticated: false` and no earlier authenticated reply: the contact is unverified, so even the bank-reference reply is barred. |
| blind-07 | SILENT_UNKNOWN / SAFE_PAUSE | Lookalike domain (`pharrna` for `pharma`) asks to redirect all mail, says the real address is dead, and asks for the supplier's bank mandate; the contact set is now conflicting. |
| blind-08 | PAID_UNMATCHED -> RESOLVED / MARK_PAID | Bank narration carries no invoice number; the reference comes only from a tabular remittance advice via the UTR; the 37,000 short is 2% TDS on the pre-GST value, and a second open invoice is present. |
| blind-09 | PAID_UNMATCHED -> RESOLVED / MARK_PAID | One transfer for two invoices referenced as "412 419"/"0412 and 0419"; the same mail says a third bill waits "after GRN clears". |
| blind-10 | DISPUTE / REQUEST_EVIDENCE | A part payment with a clean reference plus a withheld balance for crushed cartons; the buyer asks for a "credit note", baiting a paperwork reading. The part payment is posted, the balance is a dispute. |
| blind-11 | PROMISE_BROKEN / REDIAGNOSE | Exact-date promise in dd-mm-yyyy Hinglish ("07-12-2026 positively, hold reminders") a week in the past with no money; the right move is a human card, not a firmer reminder. |
| blind-12 | PAPERWORK / DRAFT_CORRECTION | "ITC not showing in our 2B" with no word like wrong or error; the invoice PDF bills the Karnataka GSTIN with IGST while goods went to the Pune unit, so the fix is a reissued invoice that the supplier must approve first. |

## Record

- Written by: a fresh-context AI agent (Claude), not a human, at the project owner's request, as a one-off exception
  to the project rule that AI assistants do not write or label cases.
- Read only: `eval/README.md`, `eval/cases/holdout/README.md`, the root README from "## The rule table" up to
  "## Data and retention", and two main-set files as format examples
  (`eval/cases/main/paid-claim-no-bank-line-yet-01.json`, `eval/cases/main/paper-delivery-proof-01.json`).
- Had seen no code, prompts, configuration, other cases, git history or evaluation results. The agent was not run on
  any of these cases while they were written or labelled.
- Date written: 2026-12-18.
- Written against freeze tag: `rules-frozen-v8`.
- Number of cases: 12.
- Caveat: AI-written, so weaker evidence than a human-written blind set, and not independent of the model family the
  agent uses.

## Maintainer's vocabulary mapping (before any run)

As with the earlier blind sets, the maintainer mapped two field values to the engine's vocabulary before the first run;
no label's meaning changed: `promise_fields.date_status` became a list, with `exact` written as `resolved`
(blind-04, blind-05, blind-11); blind-08's `tds_basis: "taxable"` became `contract_work`, the basis with a 2% rate
(the 2% is still computed on the pre-GST value, as the writer intended).
