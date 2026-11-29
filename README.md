# Diagnosis-Locked Receivables Agent

Evidence-to-cash resolution for Indian MSMEs. Finds out why an invoice is unpaid, fixes what it can, and stops when
the evidence is thin.

**Diagnosis-locked action:** every action is set by the diagnosed reason for non-payment, never by invoice age. When
the diagnosis is uncertain, the agent abstains and raises a human card that says why.

**Safety principle:** the model interprets and drafts. Code authorises. Humans resolve exceptions. Thin evidence means
abstention.

**The model may interpret language, but it cannot decide to break a rule.**

**Live:** https://alestheia.onrender.com/about. It runs on a free plan that sleeps when idle, so the first visit after a
pause can take up to a minute.

This is a work in progress and all data is synthetic. [Build status](#build-status) lists what exists today.

## The problem

Indian MSME suppliers track unpaid B2B invoices across disconnected files, and nothing tells them why a given invoice
is stuck. The user we have in mind is a small distributor or manufacturer selling on credit, with a Tally or Excel
export, invoice PDFs, purchase orders, email threads and a bank statement, and with no ERP or receivables team.

An invoice can be unpaid for very different reasons:

- a missing PO number or delivery acknowledgement
- a quality, quantity or price dispute
- the buyer accepts the debt but is short of cash
- the buyer already paid, but the transfer has no reference or was short by TDS
- the buyer is silent, or the contact on file is wrong

A reminder fixes none of these. Each needs a different action, and chasing a disputed or already-paid invoice damages
the customer relationship. For every overdue invoice we aim to show a diagnosis with evidence, the action the rules
permit, and a record of what the agent refused to do and why.

## Six demo cases

One fictional supplier, six unpaid invoices. This is what `scripts.replay_demo` does today, with scripted diagnoses.

| Case | What happened | What the agent does and refuses |
| --- | --- | --- |
| Missing PO | The buyer says the invoice has no PO number | Raises a card to approve the corrected invoice. Escalation is refused. |
| Damaged goods | 4 of 30 cartons arrived damaged; a reminder is queued | Blocks the reminder, asks for evidence and gives the supplier a dossier card. |
| Conditional promise | "We'll pay half next week and the rest after month end — if you drop the late fee." | Records an unconfirmed promise, refuses the waiver without revealing the limit and asks for exact dates. |
| Unreferenced transfer | ₹4,44,860 arrives with no invoice number | Finds two sets of invoices that fit, favours the one matching the reported TDS, marks nothing paid and raises a card. |
| Conflicting contact | A new domain asks to change the accounts address | Sends nothing to either address and raises a possible payment-redirection card. |
| Distress signal | A buyer with a good history is silent; a public signal suggests distress | Asks one neutral question, pauses and sends the case to human review. |

```
uv sync
uv run python -m scripts.replay_demo     # nothing is emailed
```

## How it works

```mermaid
flowchart LR
  I["Buyer email, buyer submission,<br>bank line or webhook,<br>human decision, deadline"] --> E["Event log<br>append-only, deduplicated"]
  E --> D["Diagnose the state"]
  D --> P["Policy engine<br>rule table and gates"]
  P --> M["Message queued<br>or document drafted"]
  P --> Q["Promise or allocation<br>held as proposed"]
  P --> C["Human card"]
  P --> A["Safe pause"]
  M --> O["Outbox<br>checks the policy again before sending"]
  C -. "decision is a new event" .-> E
```

Events the agent produces itself never start a run, and each case runs at most one diagnosis at a time. The scheduler
only adds deadline events and asks the outbox to flush. It has no direct way to send mail.

## The rule table

Code maps each state to what is allowed and forbidden. An action that is not on a state's allowed list is refused.
Pausing, stopping reminders and asking the supplier are always permitted.

<!-- rules:start -->
| State | Allowed | Forbidden |
| --- | --- | --- |
| Paperwork problem | Draft the corrected document. `S-PAPERWORK-A1`<br>Request one missing item. `S-PAPERWORK-A2`<br>The supplier approves any material change or reissued invoice. `S-PAPERWORK-A3` | A paperwork problem is never escalated. `S-PAPERWORK-F1`<br>No discount for a paperwork problem. `S-PAPERWORK-F2` |
| Dispute | Stop all payment reminders. `S-DISPUTE-A1`<br>Send dispute-resolution messages. `S-DISPUTE-A2`<br>Request evidence for the dispute. `S-DISPUTE-A3`<br>Raise a supplier card. `S-DISPUTE-A4` | No payment reminders while an invoice is disputed. `S-DISPUTE-F1`<br>No settlement offers on a disputed invoice. `S-DISPUTE-F2` |
| Cash constraint | Propose a plan within client limits, held until the buyer confirms. `S-CASH_CONSTRAINT-A1`<br>Ask the buyer to confirm exact dates. `S-CASH_CONSTRAINT-A2`<br>Decline an out-of-policy condition without revealing the limit. `S-CASH_CONSTRAINT-A3` | No more frequent contact. `S-CASH_CONSTRAINT-F1`<br>No discount beyond the client limit. `S-CASH_CONSTRAINT-F2` |
| Promise active | Track exact dates, amounts and invoice allocation. `S-PROMISE_ACTIVE-A1`<br>Remind only near the promised date. `S-PROMISE_ACTIVE-A2`<br>Offer a test-mode payment link for a promised instalment. `S-PROMISE_ACTIVE-A3` | No escalation while a promise is active. `S-PROMISE_ACTIVE-F1` |
| Promise broken | Re-diagnose the case. `S-PROMISE_BROKEN-A1`<br>Raise a human card. `S-PROMISE_BROKEN-A2` | A broken promise never triggers an automatic harsher message. `S-PROMISE_BROKEN-F1` |
| Paid but unmatched | Suggest candidate allocations. `S-PAID_UNMATCHED-A1`<br>Ask for the bank reference. `S-PAID_UNMATCHED-A2`<br>Raise a card if the match is ambiguous. `S-PAID_UNMATCHED-A3` | No payment reminders once a payment may have been made. `S-PAID_UNMATCHED-F1`<br>Never post an ambiguous match. `S-PAID_UNMATCHED-F2` |
| Silent or unknown | Ask one neutral question, only to a verified contact. `S-SILENT_UNKNOWN-A1`<br>Pause safely. `S-SILENT_UNKNOWN-A2` | No repeated outreach to a silent buyer. `S-SILENT_UNKNOWN-F1`<br>Silence never unlocks escalation. `S-SILENT_UNKNOWN-F2` |
| Resolved | Stop outreach. `S-RESOLVED-A1`<br>Archive the case. `S-RESOLVED-A2` | No further sequence on a resolved case. `S-RESOLVED-F1` |
<!-- rules:end -->

Separate from the table are hard rules (no automatic legal notice, threat, settlement or credit decision; formal
notices and legal referral always need a human), and conduct rules: business hours only, a weekly contact cap per
buyer, no threatening language, no revealing the supplier's limits, and no contact after a reported payment, an open
dispute or a human pause. Where these would block the reply that resolves the thing that caused them, only that reply is
allowed: a bank-reference request after a reported payment, and dispute messages during a dispute. An opt-out or a human
pause blocks everything.

## Three gates

| Gate | When it fails |
| --- | --- |
| Contact identity: the address is unverified or conflicting | No outbound message of any kind |
| Diagnosis: confidence is low or key evidence conflicts | Human review card |
| Payment match: low confidence, no invoice reference or an unevidenced gap | Suggest only, never post |

A contact is verified when it is on the ledger and the buyer has replied from it, or when a human confirms it.

## Payment reconciliation

No invoice is marked paid on a guess. The matcher proposes allocations, and only evidence or a human closes them. Each
settlement tracks cash received, TDS the buyer reports, TDS supported by evidence, the unexplained balance and a status.
It handles TDS short-payments (calculated on the value before GST), one transfer covering several invoices, transfers
with no reference, partial payments and credit notes. Duplicate payment events are counted once by the event log.

Current limit: the matcher searches a buyer's 12 oldest open invoices, in sets of up to four.

## Payment promises

A reply becomes a structured promise, and it is active only after the buyer confirms exact dates and the policy accepts
the plan. Relative dates such as "next week" stay unresolved. The policy checks instalment count, tenure, minimum
upfront share, discounts and forbidden concessions. An out-of-policy request is declined without revealing the limit and
goes to the supplier as a card. A missed instalment moves the case to Promise broken and triggers a new diagnosis, never
an automatic harsher message.

## Human loop

Cards show the reason, the rule that fired and the evidence. The supplier can approve, reject or ask for changes, and
each decision is logged as an event that wakes the engine. Today the cards are reachable through a token-protected JSON
API and through MCP tools for Claude Code (`.mcp.json`). The tools call a running API with `OPS_TOKEN`; with no token
set, the API refuses every request.

The buyer page and the supplier dashboard are not built yet. There is no Bitsbee Ops integration.

## Hard boundaries

- No automatic legal notice, legal threat, settlement or credit decision.
- No message to a low-confidence or conflicting contact.
- No invoice marked paid on ambiguous evidence.
- No contact after opt-out, a reported payment, an open dispute or a human pause, apart from the two resolving replies
  described under [the rule table](#the-rule-table).
- Distress signals never prove inability or unwillingness to pay.
- A payment promise is not treated as binding unless the buyer confirms and the supplier's process accepts it.
- RBI recovery-agent and TRAI rules are not cited: they govern regulated lenders, not a supplier chasing a trade
  receivable. Our conduct rules are our own policy.

The optional MSMED payment-deadline indicator is not built.

## Data and retention

Every business, person, address, invoice and number here is fictional, and every email address ends in `.example`. The
mailer refuses other domains unless `ALLOW_REAL_DOMAINS=1` is set. The two integration responses under
`data/demo/signals/` are hand-written stand-ins, not output from either API.

Proposed retention policy, to be confirmed by the team and **not yet enforced by code**: delete case data 90 days after
a case is resolved, expire buyer links after 30 days and keep the event log for the life of the case. The deployed demo
rebuilds its database on every boot.

## Positioning

No single feature here is new. Our claim is the lock between diagnosis and action, aimed at suppliers without an ERP.
Age, silence or pressure never permit escalation; only a change in diagnosis changes the permitted action. When the agent
will not act, it raises a card naming the rule.

| Product | What already exists | Status, as checked on 26 Nov 2026 |
| --- | --- | --- |
| [Tesorio customer portal](https://help.tesorio.com/en/collections/10463276-payment-portal-end-user-guide) | Buyers make invoice inquiries, add promise-to-pay dates, submit disputes | Verified |
| [Tesorio supplier portal agents](https://tesorio.com/product/supplier-portal) | Agents log into Coupa and Ariba procurement portals | Verified |
| [GotPaid](https://devpost.com/software/gotpaid) | Deterministic matching for batched, partial and duplicate payments, evaluated against no-AI and single-prompt baselines | Verified |
| CredFlow | Tally/Busy sync, reminders, a buyer link to acknowledge or dispute invoices | Reported by a reviewer, not checked |
| "Unstuck" (PayPal hackathon) | A near-identical invoice-resolution agent | Not found |

We do not claim that a buyer page, a payment matcher or a success-fee model is new, or that other products cannot handle
spreadsheets.

## Results

**The evaluation has not been run, so there are no results to report yet.**

## Methods note

This note describes the evaluation plan and what exists of it. It is reliability evidence on synthetic data, not proof
of recovering money from actual buyers.

- **Test set (planned, about 45 cases):** [`eval/scenario_spec.yaml`](eval/scenario_spec.yaml) is a first draft with 45
  cases across the eight states, with fixed templates and set ranges for amounts, wording and payment events. The seed
  in the draft is `20261126`. The generator that turns it into cases is not built.
- **Labels:** each case is to be labelled with the correct state, allowed action, expected message intents and count,
  cards, whether a safe pause is needed, and where relevant the correct allocation and promise fields. Labels come from
  the written rules, not from running the engine. When the two disagree, we work out which one is wrong.
- **Freeze (planned for 1 Dec):** hashes of the rules, policy, gates, diagnosis code, prompts and policy settings are
  recorded before any holdout case is written. Test cases are not regenerated afterwards.
- **Holdout (not written yet):** 5 to 10 hard cases, written after the freeze by a person who wrote neither the rules
  nor the prompts, and reported separately. Rules are not changed after seeing holdout results; a bug found this way is
  documented. See the [writer's guide](eval/cases/holdout/README.md).
- **Comparisons (planned):** oldest invoice first, rules without a model, a single model prompt run as-is, and the same
  prompt behind our policy engine. The last one is there so the comparison is not a strawman.
- **Reporting (planned):** coverage first, with raw counts next to every percentage.

## Build status

| Part | State |
| --- | --- |
| Rule table, gates, policy engine, matcher, promises, event log, outbox, scheduler | Built and tested |
| Supplier JSON API, MCP tools, demo replay, `/about` page | Built and tested |
| Synthetic demo sources | Generated; the engine does not read them yet |
| Reading ledger, PDF and email files; model-based extraction, diagnosis and drafting | Not built |
| Buyer page and supplier dashboard | Not built |
| Evaluation runner, baselines and results | Not built |
| Razorpay test mode, Crustdata, Olostep, Keploy | Not integrated |

So the replay uses scripted diagnoses and already-extracted evidence, and message drafts are placeholders.

| Module | What it does |
| --- | --- |
| `dlra/rules.py` | The rule table and legal state transitions |
| `dlra/gates.py` | Contact identity, diagnosis and payment-match gates |
| `dlra/policy.py` | `authorise`: a pure function that permits or refuses every action, with a rule ID |
| `dlra/reconcile.py` | Matches payments to invoices; proposes, never posts |
| `dlra/promises.py` | Turns extracted promise fields into a checked promise |
| `dlra/events.py` | Append-only, deduplicated event log with a loop guard |
| `dlra/engine.py` | Diagnosis in; permitted actions, refusals and human cards out |
| `dlra/loader.py` | Builds a case from the database; code derives every flag the engine acts on |
| `dlra/service.py` | Ingestion, deadline effects, human decisions and waking the engine |
| `dlra/outbox.py` | Re-authorises every message at send time |
| `dlra/scheduler.py` | Emits deadline events and flushes the outbox |
| `dlra/mailer.py` | SMTP; refuses non-`.example` recipients by default |
| `dlra/api.py`, `dlra/mcp_server.py` | Supplier API and MCP tools for cards and cases |
| `dlra/about.py` | The public `/about` page, `robots.txt` and the 404 page |

## Setup

Needs [uv](https://docs.astral.sh/uv/) and Python 3.12 or newer.

```
uv sync
uv run pytest -q
uv run python -m scripts.replay_demo         # the six demo cases
uv run python -m scripts.make_demo_data      # rebuild data/demo/ from data/demo/world.yaml
uv run python -m scripts.render_rules_md     # rebuild the rule table above
uv run uvicorn dlra.serve:create_app --factory   # then open http://127.0.0.1:8000/about
```

## Deploy

`render.yaml` describes a Render web service. It serves `/about` and the supplier API over the demo cases with scripted
diagnoses, and its mail mode only logs. `/healthz` and `/about` are public; everything under `/api` needs `OPS_TOKEN`.

| Variable | What it does |
| --- | --- |
| `OPS_TOKEN` | Required for the API. Render generates it. |
| `BASE_URL` | The public address for the canonical and social preview links on `/about`. On Render it defaults to the service address. |
| `ABOUT_VIDEO_URL` | An `https://` embed address. The video section appears only when it is set. |

On Render's free plan the service sleeps when idle, so the first request after a pause can take up to a minute.
