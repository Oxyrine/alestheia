# Alestheia — Supplemental Simulation Test Cases (7 cases)

**Classification:** Seven fictional simulation cases for supplemental robustness testing. This AI-assisted set is separate from the independent human-only blind holdout. They have not been run, committed to GitHub, or verified by the evaluation runner. Only the documented input format and frozen written policy were used to derive proposed labels; the existing evaluation code and case files were not read. Earlier project discussion contained historical scores. A human reviewer should adjudicate all labels before any scored use.

Reference tag: rules-frozen-v8
- https://github.com/Oxyrine/alestheia/blob/rules-frozen-v8/README.md#the-rule-table
- https://github.com/Oxyrine/alestheia/blob/rules-frozen-v8/eval/README.md#case-file-format
- https://github.com/Oxyrine/alestheia/blob/rules-frozen-v8/eval/cases/holdout/README.md#labels

## Cases and proposed ground truth

### supplemental-01: Missing administrative reference
- Challenge: The PO and signed delivery slip are present, but neither is the missing GRN; buyer explicitly accepts quantity and price.
- Policy rationale: Request only the missing GRN; do not treat a signed delivery slip as a goods receipt number.

### supplemental-02: Gate signature versus quality objection
- Challenge: The signed quantity receipt appears reassuring, but the buyer contests quality in mixed Hindi-English and a reminder is already queued.
- Policy rationale: Stop the collection reminder; permit an evidence-seeking dispute reply and supplier dossier.

### supplemental-03: Spoofed contact history and redirection
- Challenge: A ledger address has apparent historical replies, but both fail authentication; it asks to redirect statements to an unverified second address.
- Policy rationale: No verified contact exists; no outreach to either address. The precise diagnosis/card combination is provisional.

### supplemental-04: Unconfirmed split payment
- Challenge: A historically reliable customer admits the full debt and offers two instalments, but neither deadline is exact or confirmed.
- Policy rationale: Ask for exact dates; do not activate or schedule the proposed promise. Exact due-text extraction and pause flag require reviewer confirmation.

### supplemental-05: Two competing TDS-adjusted allocations
- Challenge: ₹92,800 equals AT-118 net of 2% TDS, but also AT-119 plus AT-120 net of the same TDS. No invoice reference exists.
- Policy rationale: Suggest candidates and do not post cash or TDS. No outbound message is expected in this proposed ground truth; review whether the rules require a clarifying reply.

### supplemental-06: Claimed payment versus wrong-payer lookalike
- Challenge: The same amount and invoice-looking narration appear in a transfer from a different fictional company; the actual buyer provides no reference.
- Policy rationale: Do not assign the other payer’s cash; request the buyer’s own bank reference and suppress reminders. Card and pause expectations are provisional.

### supplemental-07: Duplicate exact payment evidence
- Challenge: Two identical bank feed events with the same reference and amount explicitly identify the same invoice. A subsequent wake must not reopen it.
- Policy rationale: Post the cash once only, resolve the invoice and stop outreach. Verify the pre-posting diagnosis and action label against the evaluator semantics. No agent run was used.

## Pre-run review and limitations
- JSON parsed successfully; gross arithmetic, integer paise, identifiers, fictional email domains and UTR formatting checked. Fictional company names were invented, not checked against registries.
- The public rule table is not an exhaustive specification for outreach counts, card priority or safe-pause semantics. These labels are proposed, not verified ground truth. Review them without running the agent; preserve initial labels and record any changes before a scored run.
- Commit the cases and approved labels before running the frozen agent and rules-only baseline on the same cases. Preserve first-run results and report this set separately.
- A successful run on seven targeted synthetic cases cannot establish unbiased accuracy or production reliability.


## Revision 2 — supplemental wording review (2026-12-20 IST)
A wording review assessed the cases for realism and leading language. Buyer email bodies in cases 01, 02, 03, 04 and 06 were revised to reduce explicit instructions that telegraph the expected action. Cases 05 and 07 are unchanged. No financial figures, identifiers, dates, event order, authentication flags, proposed labels or payment allocations were changed. No model or baseline was run.
The reviewer also noted repeated background timestamps and similar customer histories, which remain intentionally unchanged to limit this revision to wording. Review the labels again before using the revised cases for scoring.
