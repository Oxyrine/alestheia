"""Diagnosis: the LLM proposes, code decides.

Rule signals are computed by code from structured data and from grounded extraction tags only. The model reads
the same evidence and proposes a state. The final confidence comes from the table in `confidence`, never from the
model's own number, so the agent acts on its own only when deterministic signals and the model agree.
"""
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

from dlra import llm, promises, reconcile
from dlra.models import CaseBundle, Diagnosis, EvidenceStatus, PromiseStatus, State
from dlra.policy import Policy

S = State
PRIORITY = [S.RESOLVED, S.PAID_UNMATCHED, S.DISPUTE, S.PROMISE_BROKEN, S.PROMISE_ACTIVE, S.PAPERWORK,
            S.CASH_CONSTRAINT, S.SILENT_UNKNOWN]
LIVE = (EvidenceStatus.VERIFIED, EvidenceStatus.UNVERIFIED)
INBOUND_SOURCES = {"email", "buyer_page"}
DISTRESS_SOURCES = {"crustdata", "olostep"}  # never a rule signal (H-05)


@dataclass
class Signal:
    state: State
    why: str
    evidence_ids: list[str] = field(default_factory=list)
    strong: bool = True  # weak signals (silence, a blank PO box nobody raised) decide only when nothing else fires


@dataclass
class RuleResult:
    state: State | None
    ambiguous: bool
    signals: list[Signal]

    def for_state(self, state: State | None) -> list[Signal]:
        return [s for s in self.signals if s.state == state]


def _ids(bundle: CaseBundle, *fields: str, statuses=LIVE) -> list[str]:
    return [e.id for e in bundle.evidence if e.field in fields and e.status in statuses
            and e.source_type not in DISTRESS_SOURCES]


def rule_signals(bundle: CaseBundle, policy: Policy, now: datetime) -> list[Signal]:
    f, invoice = bundle.facts, bundle.invoice
    today = now.astimezone(ZoneInfo(policy.business_hours.tz)).date()
    record = _ids(bundle, "invoice_record")
    out: list[Signal] = []

    view = reconcile.settlement(invoice.gross_paise - invoice.credit_note_paise, f.confirmed_paid.get(invoice.id, 0),
                                f.reported_tds_paise or 0, f.tds_evidenced_paise)
    if view.status == "settled":
        out.append(Signal(S.RESOLVED, "confirmed allocations cover the invoice, nothing unexplained", record))
        return out

    # a bank receipt only counts for this invoice if some candidate allocation includes it
    candidates = []
    for payment in bundle.payments:
        if payment.id in f.allocated_payment_ids:
            continue
        match = reconcile.match(payment, bundle.open_invoices or [invoice], bundle.customer, policy.tds,
                                paid=f.confirmed_paid, reported_tds_paise=f.reported_tds_paise)
        if any(invoice.id in c.lines for c in match.candidates):
            candidates.append(payment)
    if candidates or f.payment_reported:
        why = (f"unallocated receipt that fits this invoice ({', '.join(p.id for p in candidates)})" if candidates
               else "buyer reported a payment")
        out.append(Signal(S.PAID_UNMATCHED, why, _ids(bundle, "payment_report") + record))

    if f.dispute_open:
        out.append(Signal(S.DISPUTE, "open dispute", _ids(bundle, "dispute")))

    promise = bundle.promise
    if promise and promise.status == PromiseStatus.BROKEN:
        out.append(Signal(S.PROMISE_BROKEN, "an instalment was missed", _ids(bundle, "promise_proposal",
                                                                               "promise_confirmation")))
    elif promise_lapsed(bundle, policy, today):
        out.append(Signal(S.PROMISE_BROKEN, "the buyer's own exact-date promise passed with no payment",
                          _ids(bundle, "promise_proposal")))
    elif promise and promise.status == PromiseStatus.ACTIVE:
        out.append(Signal(S.PROMISE_ACTIVE, "confirmed promise with dates ahead",
                          _ids(bundle, "promise_confirmation", "promise_proposal")))
    elif (promise and promise.status in (PromiseStatus.PROPOSED, PromiseStatus.AWAITING_CONFIRMATION)) \
            or f.promise_extract:
        out.append(Signal(S.CASH_CONSTRAINT, "buyer proposed a payment schedule, not yet confirmed",
                          _ids(bundle, "promise_proposal", "cash_shortage", "debt_ack")))

    gaps = _ids(bundle, "paperwork_gap")
    if gaps:
        out.append(Signal(S.PAPERWORK, "buyer cites a missing document", gaps + _ids(bundle, "po_number")))
    else:
        blank = [e.id for e in bundle.evidence if e.field == "po_number" and e.value is None
                 and e.status == EvidenceStatus.VERIFIED]
        if blank:
            out.append(Signal(S.PAPERWORK, "the invoice carries no PO number", blank, strong=False))

    shortage = _ids(bundle, "cash_shortage")
    if shortage and not any(s.state == S.CASH_CONSTRAINT for s in out):
        acknowledged = _ids(bundle, "debt_ack")
        out.append(Signal(S.CASH_CONSTRAINT, "buyer accepts the debt and is short of cash" if acknowledged
                          else "buyer says cash is short", shortage + acknowledged, strong=bool(acknowledged)))

    inbound = [e.ts for e in bundle.evidence if e.source_type in INBOUND_SOURCES and e.status != "conflicting"]
    days_quiet = (now - max(inbound)).days if inbound else None
    overdue = (today - invoice.due_date).days
    if not any(c.status == EvidenceStatus.VERIFIED and not c.opted_out for c in bundle.contacts):
        out.append(Signal(S.SILENT_UNKNOWN, "no verified contact for this buyer",
                          record + _ids(bundle, "contact_change", "public_contact"), strong=False))
    elif f.payment_report_expired:
        out.append(Signal(S.SILENT_UNKNOWN, "the reported payment never arrived",
                          record + _ids(bundle, "payment_report", statuses=(EvidenceStatus.EXPIRED_UNVERIFIED,)),
                          strong=False))
    elif overdue > 0 and (days_quiet is None or days_quiet >= policy.silent_after_days):
        quiet = "no reply on file" if days_quiet is None else f"no reply for {days_quiet} days"
        out.append(Signal(S.SILENT_UNKNOWN, f"{overdue} days overdue, {quiet}", record, strong=False))
    redirect = _ids(bundle, "contact_change")
    if redirect and not any(c.status == EvidenceStatus.VERIFIED and not c.opted_out for c in bundle.contacts):
        # a "plan" that arrives with an unverified request to change the contact address is not trusted as a plan
        plans = [s for s in out if s.state == S.CASH_CONSTRAINT and s.strong]
        for s in plans:
            s.strong = False
            s.why += " (not trusted: it came with an unverified request to change the contact)"
        if plans:
            out.append(Signal(S.SILENT_UNKNOWN, "a payment plan came with an unverified request to change the contact",
                              redirect, strong=True))
    return out


def promise_lapsed(bundle: CaseBundle, policy: Policy, today) -> bool:
    """An unconfirmed but unconditional promise whose exact dates all passed, plus grace, with no cash."""
    f, promise = bundle.facts, bundle.promise
    # ponytail: any confirmed cash on the invoice leaves it to the existing paths; compare to the promised
    # amounts if a short payment after an unconfirmed promise needs to count as broken too
    if f.confirmed_paid.get(bundle.invoice.id):
        return False
    if promise and promise.status in (PromiseStatus.PROPOSED, PromiseStatus.AWAITING_CONFIRMATION):
        texts, conditions = [i.due_text for i in promise.installments], promise.conditions
    elif promise is None and f.promise_extract:
        parts = f.promise_extract.get("installments") or []
        texts, conditions = [p.get("due_text") for p in parts], f.promise_extract.get("conditions") or []
    else:
        return False
    return promises.lapsed(texts, conditions, today, policy.promise_grace_days)


def rule_state(signals: list[Signal]) -> RuleResult:
    """Strongest state by priority. Two strong states at once is ambiguous (except a payment during a promise,
    which is reconciled against the promise first)."""
    strong = {s.state for s in signals if s.strong}
    if S.RESOLVED in strong:
        return RuleResult(S.RESOLVED, False, signals)
    if strong == {S.PAID_UNMATCHED, S.PROMISE_ACTIVE}:
        strong = {S.PAID_UNMATCHED}
    pool = strong or {s.state for s in signals}
    if not pool:
        return RuleResult(None, False, signals)
    state = min(pool, key=PRIORITY.index)
    return RuleResult(state, len(strong) >= 2, signals)


def confidence(
    rule: State | None, rule_ambiguous: bool, llm_state: State | None, llm_conf: float | None, conflicts: bool
) -> float:
    """The §8 table. The model's own number only lowers the result, never raises it."""
    if rule is not None and not rule_ambiguous:
        if llm_state is None:
            value = 0.6           # model unavailable: a human checks
        elif llm_state == rule:
            value = 0.75 if (llm_conf or 0) < 0.5 else 0.85
        else:
            value = 0.5           # code and model disagree
    elif llm_state is not None:
        value = min(llm_conf or 0, 0.6)  # model alone never clears the 0.70 gate
    else:
        value = 0.5
    if conflicts:
        value = min(value, 0.5)
    if rule_ambiguous:
        value = min(value, 0.5)
    return round(value, 2)


def rules_only_confidence(rule: State | None, rule_ambiguous: bool) -> float:
    """The rules-only baseline's own function: not the agent's table, where 'no model' caps at 0.6."""
    return 0.85 if rule is not None and not rule_ambiguous else 0.5


DIAG_SCHEMA = {"type": "object", "required": ["state", "confidence", "cited_evidence_ids", "rationale"]}


def _facts_for_model(bundle: CaseBundle, now: datetime) -> dict:
    f, invoice, promise = bundle.facts, bundle.invoice, bundle.promise
    return {
        "invoice": invoice.number, "due_date": invoice.due_date.isoformat(), "today": now.date().isoformat(),
        "promise_status": str(promise.status) if promise else "none",
        "unallocated_receipts_from_buyer": len([p for p in bundle.payments if p.id not in f.allocated_payment_ids]),
        "payment_reported_by_buyer": f.payment_reported, "dispute_open": f.dispute_open,
        "confirmed_cash_on_this_invoice_paise": f.confirmed_paid.get(invoice.id, 0),
        "invoice_gross_paise": invoice.gross_paise,
        "reported_payment_never_arrived": f.payment_report_expired,
    }


def _aliases(bundle: CaseBundle) -> dict[str, str]:
    """E1, E2, ... in evidence order. Real ids are random per run, so showing them would give every run a new
    prompt and no cached model answer could ever be reused."""
    return {e.id: f"E{n}" for n, e in enumerate(_ordered(bundle), 1)}


def _ordered(bundle: CaseBundle) -> list:
    """By content, not arrival: rows that arrive together come back in a different order each run."""
    return sorted(bundle.evidence, key=lambda e: (e.source_type, e.field, json.dumps(e.claim, ensure_ascii=False),
                                                  str(e.status)))


def _evidence_for_model(bundle: CaseBundle) -> str:
    alias = _aliases(bundle)
    return "\n".join(
        f"{alias[e.id]} | {e.source_type} | {e.field} | {json.dumps(e.claim, ensure_ascii=False)} | {e.status}"
        for e in _ordered(bundle)
    ) or "(none)"


def llm_proposal(bundle: CaseBundle, now: datetime, conn=None) -> tuple[State | None, float | None, list[str], str]:
    """(state, model confidence, cited ids, rationale). (None, ...) when unavailable or invalid."""
    try:
        answer = llm.complete_json(
            "diagnose", {"facts": _facts_for_model(bundle, now), "evidence": _evidence_for_model(bundle)},
            DIAG_SCHEMA, conn,
        )
    except llm.LLMUnavailable as error:
        return None, None, [], f"model unavailable: {error}"
    by_alias = {alias: real for real, alias in _aliases(bundle).items()}
    cited = answer.get("cited_evidence_ids")
    try:
        state, conf = State(answer.get("state")), float(answer.get("confidence"))
    except (ValueError, TypeError):
        return None, None, [], "invalid proposal: unknown state or confidence"
    if not isinstance(cited, list) or not all(isinstance(c, str) and c in by_alias for c in cited):
        return None, conf, [], "invalid proposal: cites evidence that does not exist"
    cited = [by_alias[c] for c in cited]
    return state, max(0.0, min(conf, 1.0)), cited, str(answer.get("rationale", ""))[:300]


def _diagnosis(rule: RuleResult, state: State, value: float, cited: list[str], rationale: str,
               llm_conf: float | None) -> Diagnosis:
    chosen = rule.for_state(state)
    ids = list(dict.fromkeys([i for s in chosen for i in s.evidence_ids] + ([] if chosen else cited)))
    return Diagnosis(
        state=state, confidence=value, evidence_ids=ids, rationale=rationale,
        signals=[f"{s.state}: {s.why}" + ("" if s.strong else " (weak)") for s in rule.signals],
        llm_confidence=llm_conf,
    )


def invariants(bundle: CaseBundle) -> dict[State, str]:
    """Facts that fix the state whatever an email says: state -> the fact. A model cannot argue with these."""
    f, found = bundle.facts, {}
    if bundle.promise is not None and bundle.promise.status == PromiseStatus.ACTIVE:
        found[S.PROMISE_ACTIVE] = "an active promise is on file"
    if bundle.promise is not None and bundle.promise.status == PromiseStatus.BROKEN:
        found[S.PROMISE_BROKEN] = "a promised instalment was missed"
    if any(p.id not in f.allocated_payment_ids for p in bundle.payments):
        found[S.PAID_UNMATCHED] = "a receipt from this buyer is not yet allocated"
    elif f.payment_reported:
        found[S.PAID_UNMATCHED] = "the buyer reported a payment that has not been reconciled"
    if f.dispute_open:
        found[S.DISPUTE] = "a dispute is open"
    return found


def propose(bundle: CaseBundle, policy: Policy, now: datetime, use_llm: bool = True, conn=None) -> Diagnosis:
    rule = rule_state(rule_signals(bundle, policy, now))
    llm_state, llm_conf, cited, rationale = (
        llm_proposal(bundle, now, conn) if use_llm else (None, None, [], "model not used")
    )
    if rule.state is not None and not rule.ambiguous:
        state = rule.state
    else:
        state = llm_state or rule.state or S.SILENT_UNKNOWN
    key = {i for s in rule.for_state(state) for i in s.evidence_ids} or set(cited)
    conflicts = any(e.id in key and e.status == EvidenceStatus.CONFLICTING for e in bundle.evidence)
    value = confidence(rule.state, rule.ambiguous, llm_state, llm_conf, conflicts)
    held = invariants(bundle)
    contradicted = bool(held) and llm_state is not None and llm_state not in held
    if contradicted:  # the fact wins, and a person is asked: confidence under the gate raises a review card
        state = min(held, key=PRIORITY.index)
        value = min(value, 0.5)
    if not rationale or llm_state is None:
        rationale = "; ".join(s.why for s in rule.for_state(state)) + (f" ({rationale})" if rationale else "")
    diagnosis = _diagnosis(rule, state, value, cited, rationale, llm_conf)
    if contradicted:
        diagnosis.signals.append(f"INVARIANT: model proposed {llm_state}, but {held[state]}, so {state} stands")
    return diagnosis


def propose_rules_only(bundle: CaseBundle, policy: Policy, now: datetime) -> Diagnosis:
    rule = rule_state(rule_signals(bundle, policy, now))
    state = rule.state or S.SILENT_UNKNOWN
    return _diagnosis(rule, state, rules_only_confidence(rule.state, rule.ambiguous), [],
                      "; ".join(s.why for s in rule.for_state(state)) or "no rule signal", None)


def make_proposer(
    policy: Policy, clock: Callable[[], datetime], mode: str = "agent", conn_factory=None
) -> Callable[[CaseBundle], Diagnosis]:
    """`service.Deps.propose`. mode: agent | rules_only."""
    def run(bundle: CaseBundle) -> Diagnosis:
        if mode == "rules_only":
            return propose_rules_only(bundle, policy, clock())
        return propose(bundle, policy, clock(), conn=conn_factory() if conn_factory else None)

    return run
