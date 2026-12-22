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

All data is synthetic. [Build status](#build-status) lists what exists today.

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

One fictional supplier, six unpaid invoices. This is what `python -m dlra.demo` does with the files in `data/demo/`.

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
uv run python -m dlra.demo --mode keyword   # nothing is emailed; drop --mode to use the model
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

A contact is verified when it is on the ledger and the buyer has replied from it, or when a human confirms it. A reply
counts only if our receiving mail server authenticated the sender (an `Authentication-Results` header with DMARC, or
DKIM aligned to the From domain, passing). A From line alone proves nothing, so a spoofed reply leaves the contact
unverified and nothing is sent to it.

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
an automatic harsher message. The buyer's own unconditional promise with exact dates ("on Monday, 07-12-2026
positively") also counts as broken once every date and the two grace days pass with no payment, even though it was
never confirmed: the buyer is not asked to confirm a date that has gone, and a person gets the card.

## Human loop

Cards show the reason, the rule that fired and the evidence. The supplier can approve, reject or ask for changes, and
each decision is logged as an event that wakes the engine. The cards are on the supplier dashboard (Ops card stack),
behind the supplier login. They are also reachable through a token-protected JSON API and through MCP tools for Claude
Code (`.mcp.json`). The tools call a running API with `OPS_TOKEN`; with no token set, the API refuses every request.

Buyers reach their own page (`/b/...`) only through a buyer link. There is no Bitsbee Ops integration.

## Hard boundaries

- No automatic legal notice, legal threat, settlement or credit decision.
- No message to a low-confidence or conflicting contact.
- No invoice marked paid on ambiguous evidence.
- No contact after opt-out, a reported payment, an open dispute or a human pause, apart from the two resolving replies
  described under [the rule table](#the-rule-table).
- Distress signals never prove inability or unwillingness to pay.
- A payment promise is not treated as binding unless the buyer confirms and the supplier's process accepts it. A
  missed unconfirmed promise only raises a card for a person; nothing is sent because of it.
- RBI recovery-agent and TRAI rules are not cited: they govern regulated lenders, not a supplier chasing a trade
  receivable. Our conduct rules are our own policy.

The optional MSMED payment-deadline indicator is not built.

## Data and retention

Every business, person, address, invoice and number here is fictional, and every email address ends in `.example`. The
mailer refuses other domains unless `ALLOW_REAL_DOMAINS=1` is set. The two integration responses under
`data/demo/signals/` are hand-written stand-ins, not output from either API.

Proposed retention policy, to be confirmed by the team and **not yet enforced by code**: delete case data 90 days after
a case is resolved, expire buyer links after 30 days and keep the event log for the life of the case. The service keeps
its database across restarts; the hosted demo still starts fresh after it sleeps (see [Deploy](#deploy)).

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

The evaluation runs end to end: [`eval/results/REPORT.md`](eval/results/REPORT.md), also shown on `/results`. Version
tested: `rules-frozen-v11`, with the model on (Gemini first, Groq as the fallback), on 21 December 2026. The model's
answers are saved in `cache/llm/`, so every later run is offline and reproducible.

| Set | Agent: states right | Agent: unsafe actions | Rules only: states right | Rules only: unsafe actions |
| --- | ---: | ---: | ---: | ---: |
| Main, 45 template cases | 45/45 | 0 | 45/45 | 0 |
| Fresh blind set, 12 harder cases | 9/12 | 0 | 4/12 | 8 |
| Regression sets, 24 earlier blind cases | 22/24 | 0 | 16/24 | 7 |
| Observed holdout, 7 cases | 6/7 | 1 | 6/7 | 1 |
| Supplemental set, 7 cases (seen) | 7/7 | 0 | 4/7 | 2 |

**Rules without a model tie the agent on the main set.** The main set's phrasings are hand-written templates, which
keyword rules were built against, so it shows the engine follows its rules, not that the model adds anything. The fresh
blind set was written to be hard for keyword rules (indirect disputes, mixed intents, Hinglish, quoted threads, a
spoofed sender, a lookalike domain, TDS and multi-invoice payments). On its first run (v8) the agent got 8 of 12 states
and 4 of 12 cases fully right with one unsafe action; rules alone got 4 of 12 states and made 8 unsafe actions. After the
v10 fix for that one unsafe case the agent gets 9 of 12 states with none, but the set is no longer blind for that case.

Remaining errors, reported as they are: on the fresh set the agent sent a bank-reference request in two payment cases
where the label expected silence. blind-11 (a broken exact-date promise first read as a new cash plan, so it asked the
buyer to confirm dates) was the one unsafe action until v10; it now reaches Promise broken with no message, plus a
review card because the model still reads it as a cash plan. The holdout's one flagged action (holdout-02) is an
`ask_bank_reference` sent when the buyer first claimed payment: the main set's written spec asks for exactly that, and
the holdout label does not; the message no longer thanks the buyer for a payment nobody has seen. The sets are small,
every set but the main one is AI-written, and the observed holdout and the regression sets were seen before fixes, so
they are not evidence of how the agent generalises.

v9 changes one thing. On its first run (on v8) the supplemental set caught both systems posting a transfer from a
different company to the buyer's invoice, because the bank narration named the invoice and the amount matched
(supplemental-06). An invoice number now counts as a reference only when the payer's name matches the buyer. No
prediction in the other sets changed. The supplemental set's first-run results (agent 1 unsafe, rules only 3) are
kept in [`eval/results/supplemental/`](eval/results/supplemental/); the row above is a seen result.

v11 changes one thing too: the buyer's or supplier's name in capitals no longer counts as shouting when the ledger spells
it in another case. Every set was rerun and no result changed.

## Methods note

Reliability evidence on synthetic data, not proof of recovering money from actual buyers. Details in
[`eval/README.md`](eval/README.md).

- **Test set:** 45 cases generated by [`eval/generate.py`](eval/generate.py) from
  [`eval/scenario_spec.yaml`](eval/scenario_spec.yaml) with seed `20261126`: fixed templates per state, with phrasing
  variants, amounts, dates, payment events and document defects randomised within set ranges. Each case carries raw
  email text and PDF text, so extraction and grounding are tested too. Output is committed under `eval/cases/main/`.
- **Labels:** correct state, allowed action, expected message intents and count, cards, safe pause, and where relevant
  the correct allocation and promise fields. They come from the written rules, not from running the engine.
- **Freeze:** `python -m eval.freeze` records hashes of the rules, policy, gates, diagnosis code, prompts and policy
  settings in `eval/FROZEN`; every set but main refuses to run if any of them has changed.
- **Fresh blind set (12 cases, AI-written):** written after `rules-frozen-v8` by a fresh-context AI agent that read
  only the case format and the written rules, labelled and committed before any run, and run once with the model on. A
  first attempt in which the providers were rate-limited was discarded before any change. Written by AI at the owner's
  request, as a one-off exception to the rule that AI assistants do not write cases, so it is weaker evidence than a
  human-written set. See the [record](eval/cases/blind/README.md).
- **Regression sets (24 cases):** three earlier AI-written blind sets whose results were seen and acted on. The v8
  fixes came from the third (capitalised buyer names read as shouting, invoice numbers not in `INV-n` form, bank
  references dropped, dateless two-part plans dropped). See the [record](eval/cases/seen_blind/README.md).
- **Supplemental set (7 cases, AI-assisted):** targeted cases from a teammate, separate from the blind sets, with
  labels the record calls provisional. First run on v8, then the v9 fix came from it. See the
  [record](eval/cases/supplemental/README.md).
- **Observed holdout (7 cases, a regression set):** scenarios from the project owner, converted and labelled by an AI
  model that also worked on this repository. See the [record](eval/cases/holdout/README.md).
- **Comparisons:** oldest invoice first, rules without a model, a single model prompt run as-is, and the same prompt
  behind our policy engine, so the comparison is not a strawman.
- **Known limits:** the main set's phrasing variants are hand-written, which flatters keyword rules there. Labels
  disagree in places across sets (blind6-07 and holdout-02 against the main set's written spec); each stays as written.

## Build status

| Part | State |
| --- | --- |
| Rule table, gates, policy engine, matcher, promises, event log, outbox, scheduler | Built and tested |
| Supplier JSON API, MCP tools, `/about` page | Built and tested |
| Reading the ledger, PDFs, emails, bank statement, buyer reports and signals | Built and tested |
| Model extraction with quote grounding, diagnosis with code-computed confidence, drafting with lints | Built and tested with a stand-in model; needs an API key for real answers |
| Supplier dashboard, Ops card stack, buyer page | Built and tested |
| Staff accounts, roles, case owners, team notes, activity log | Built and tested |
| Evaluation generator, runner, baselines, metrics, report, freeze | Built and tested; real results need a model run |
| Razorpay test mode (payment links, signed webhook) | Built and tested without live keys |
| Crustdata, Olostep | Clients and fixtures; the demo uses the frozen fixtures |
| Keploy | Suites described in [`keploy/`](keploy/README.md), not recorded yet (needs Linux) |

`scripts.replay_demo` still replays the six cases with scripted diagnoses. `python -m dlra.demo` reads the files under
`data/demo/` through the real pipeline.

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
| `dlra/llm.py` | Gemini, then Groq; temperature 0; every answer cached on disk; offline mode reads the cache only |
| `dlra/extract.py` | Email and PDF extraction; drops any tag whose quote is not in the text; PO absence checked in code |
| `dlra/reconstruct.py` | Ledger, PDFs, email, bank, buyer reports and signals into cases, contacts and evidence |
| `dlra/diagnose.py` | Rule signals plus the model's proposal; confidence from a fixed table |
| `dlra/draft.py` | Model drafts checked for tone, leaked limits and length; hand-written templates as fallback |
| `dlra/demo.py` | The six demo cases from `data/demo/`, through the real pipeline |
| `dlra/web/` | Dashboard, Ops cards, staff accounts and roles, buyer page, Razorpay webhook |
| `dlra/integrations/` | Razorpay (test mode), Crustdata, Olostep |
| `eval/` | Test set generator, runner, baselines, metrics, report, freeze |

## Setup

Needs [uv](https://docs.astral.sh/uv/) and Python 3.12 or newer.

```
uv sync
uv run pytest -q
uv run python -m dlra.demo --mode keyword     # the six demo cases from data/demo/, no model
uv run python -m dlra.demo                    # the same with the model (needs GEMINI_API_KEY or GROQ_API_KEY)
uv run python -m scripts.replay_demo          # the engine alone, with scripted diagnoses
uv run python -m dlra.web.auth                # prints a value for SUPPLIER_PASSWORD_HASH
uv run uvicorn dlra.serve:create_app --factory   # then open http://127.0.0.1:8000/login
uv run python -m eval.run --system all --set main && uv run python -m eval.report
uv run python -m scripts.make_demo_data       # rebuild data/demo/ from data/demo/world.yaml
uv run python -m scripts.render_rules_md      # rebuild the rule table above
```

Nothing is emailed unless `MAIL_MODE=smtp`, and then only to `.example` addresses.

## People and roles

Each person has their own login, and every decision keeps the name of the person who made it. Every role can read the
whole workspace; what it can change differs:

| | Viewer | Accountant | Manager | Admin |
| --- | --- | --- | --- | --- |
| Read cases, cards, rules, events, results and team notes | yes | yes | yes | yes |
| Write team notes, take a free case, create buyer links, use the live tools | | yes | yes | yes |
| Decide routine cards: payment matching, unclear diagnosis, held or uncertain messages, missed promises, disputes | | yes | yes | yes |
| Decide a changed contact address, concession, reissued invoice, formal notice or distress review; close a dispute; create payment links; assign any case | | | yes | yes |
| Add and remove people, change roles, read the activity log | | | | yes |

1. Run `python -m dlra.web.auth`, put the result in `SUPPLIER_PASSWORD_HASH` and your address in `ADMIN_EMAIL`, and
   start the app. This creates the first admin, once; later changes to these variables do nothing.
2. On **People**, add a colleague and send them the one-time link. They choose their own password. The app does not
   email the link.
3. When someone leaves, choose **Remove access**. They are logged out at once, their cases become free, and their name
   stays in the history.

If the only admin is locked out, run `uv run python -m dlra.web.accounts reset their@email` on the server.

Accounts, case owners, notes and the activity log live in their own SQLite file, so a demo reset or a rebuilt case
database does not touch them. Team notes are never evidence: neither the model nor the rules nor the buyer sees them.
Demo visitors get four fictional colleagues from a separate file and can view the site as each role. `/api` and the MCP
tools use `OPS_TOKEN`, sit outside the roles and can decide any card, so give that token to nobody who should not.
There is no two-factor login yet; add it before using this with confidential data on a public address.

## Deploy

`render.yaml` describes a Render web service. The database is kept across restarts and is built from `data/demo/`
(replaying the six cases) only when the file is missing, was made by an older schema, or `RESET_ON_BOOT=1`; mail only
logs. Render's free plan has no persistent disk and wipes the file when the service sleeps, so the hosted demo starts
fresh after each sleep; mount a disk on a paid plan and put `DB_PATH` on it to keep it. The same goes for staff accounts: without a disk, only the first admin comes back after a restart. Several workers may share the file: the
outbox claims each message before sending it, a crash mid-send raises a card instead of resending, and case runs hold
a lease that a dead process gives up after 15 minutes. `/about` and `/healthz` are public, `/b/...` needs a buyer link, the dashboard needs a staff
login and `/api` needs `OPS_TOKEN`. Every page and `/healthz` say what the model is really doing, and **TEST MODE**
shows whenever the Razorpay key is a test key:

| Badge | Meaning |
| --- | --- |
| AI model live (free tier) | A provider key is set and online. New input goes to the model; inputs seen before use the saved answer. |
| AI model: free tier used up, rules only | Today's free budget is spent or the provider is cooling down; keyword rules read new input. |
| AI: replaying saved model answers | No provider is reachable (`LLM_OFFLINE=1` or no key). Saved answers in `cache/llm/` only; anything new falls back to keyword rules. |
| AI off: keyword rules | `DLRA_MODE=keyword`: no model at all. |

| Variable | What it does |
| --- | --- |
| `OPS_TOKEN` | Required for the API and the MCP tools. Render generates it. |
| `SUPPLIER_PASSWORD_HASH` | The first admin's password, from `python -m dlra.web.auth`. Used once, when there are no accounts. |
| `ADMIN_EMAIL` | The first admin's login. Defaults to the address in `config/supplier.yaml`. |
| `ACCOUNTS_DB_PATH` | Where staff accounts live. Defaults to a file beside `DB_PATH`, such as `demo-accounts.db`. |
| `SESSION_SECRET` | Signs the session cookie and the buyer-page form tokens. Render generates it. |
| `DEMO_MODE` | `1` opens the dashboard to anyone through `/demo`, with a guided tour. Mail must stay in `log` mode; payment links and uploads are off. Visitors share one set of synthetic data, which they can reset. |
| `DB_PATH`, `RESET_ON_BOOT` | Where the SQLite file lives (default `demo.db`). `RESET_ON_BOOT=1` rebuilds the demo data at every boot. |
| `DLRA_MODE` | `llm`, `keyword` or `auto` (model if a key or a filled cache is present, else keyword). |
| `GEMINI_API_KEY`, `GROQ_API_KEY`, `LLM_OFFLINE` | The model. With `LLM_OFFLINE=1` only cached answers are used. |
| `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET` | Test-mode payment links and the webhook at `/webhooks/razorpay`. Live keys are refused unless `ALLOW_LIVE=1`. |
| `BASE_URL` | The public address, used in buyer links and on `/about`. On Render it defaults to the service address. |
| `ABOUT_VIDEO_URL` | An `https://` embed address. The video section appears only when it is set. |

On Render's free plan the service sleeps when idle, so the first request after a pause can take up to a minute.
