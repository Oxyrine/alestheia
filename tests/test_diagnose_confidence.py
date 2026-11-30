"""Every row of the confidence table, the rules-only baseline's own function, and how signals combine."""
from datetime import date

import pytest
from conftest import NOW

from dlra import diagnose, llm
from dlra.diagnose import Signal, confidence, rule_state, rules_only_confidence
from dlra.models import CaseBundle, CaseFacts, Contact, Customer, Evidence, Invoice, State

S = State


@pytest.mark.parametrize("rule, ambiguous, llm_state, llm_conf, conflicts, expected", [
    (S.DISPUTE, False, S.DISPUTE, 0.8, False, 0.85),          # agree
    (S.DISPUTE, False, S.DISPUTE, 0.4, False, 0.75),          # agree but the model hedged
    (S.DISPUTE, False, S.PAPERWORK, 0.9, False, 0.5),         # disagree
    (None, False, S.DISPUTE, 0.9, False, 0.6),                # model alone, capped
    (None, False, S.DISPUTE, 0.4, False, 0.4),
    (S.DISPUTE, True, S.DISPUTE, 0.9, False, 0.5),            # two strong signals at once
    (S.DISPUTE, False, None, None, False, 0.6),               # model unavailable
    (S.DISPUTE, False, S.DISPUTE, 0.9, True, 0.5),            # conflicting key evidence
    (None, False, None, None, False, 0.5),
])
def test_confidence_table(rule, ambiguous, llm_state, llm_conf, conflicts, expected):
    assert confidence(rule, ambiguous, llm_state, llm_conf, conflicts) == expected


def test_only_agreement_clears_the_gate():
    gate = 0.70
    assert confidence(S.DISPUTE, False, S.DISPUTE, 0.9, False) >= gate
    for args in [(None, False, S.DISPUTE, 1.0, False), (S.DISPUTE, False, None, None, False),
                 (S.DISPUTE, False, S.PAPERWORK, 1.0, False)]:
        assert confidence(*args) < gate


def test_rules_only_baseline_has_its_own_function():
    assert rules_only_confidence(S.DISPUTE, False) == 0.85
    assert rules_only_confidence(S.DISPUTE, True) == 0.5
    assert rules_only_confidence(None, False) == 0.5


def test_priority_and_ambiguity():
    assert rule_state([Signal(S.SILENT_UNKNOWN, "", strong=False), Signal(S.DISPUTE, "")]).state == S.DISPUTE
    both = rule_state([Signal(S.PAPERWORK, ""), Signal(S.DISPUTE, "")])
    assert (both.state, both.ambiguous) == (S.DISPUTE, True)
    weak = rule_state([Signal(S.PAPERWORK, "", strong=False), Signal(S.SILENT_UNKNOWN, "", strong=False)])
    assert (weak.state, weak.ambiguous) == (S.PAPERWORK, False)
    promise_payment = rule_state([Signal(S.PROMISE_ACTIVE, ""), Signal(S.PAID_UNMATCHED, "")])
    assert (promise_payment.state, promise_payment.ambiguous) == (S.PAID_UNMATCHED, False)


def _bundle(evidence, **facts):
    invoice = Invoice(id="INV-1", number="INV-1", customer_id="C1", issue_date=date(2026, 9, 1),
                      due_date=date(2026, 10, 1), taxable_paise=100, gst_paise=18, gross_paise=118)
    return CaseBundle(case_id="K-1", invoice=invoice, customer=Customer(id="C1", canonical_name="B"),
                      contacts=[Contact(id="c", customer_id="C1", email="a@b.example", status="verified")],
                      evidence=evidence, facts=CaseFacts(**facts))


def _ev(id, field, source="email", status="unverified"):
    return Evidence(id=id, case_id="K-1", source_type=source, source_ref="r", ts=NOW, field=field, claim="c",
                    status=status)


def test_a_distress_signal_alone_is_never_a_rule_signal(policy):
    bundle = _bundle([_ev("E1", "distress_signal", "crustdata")], distress_signal=True)
    signals = diagnose.rule_signals(bundle, policy, NOW)
    assert {s.state for s in signals} <= {S.SILENT_UNKNOWN}
    assert all("E1" not in s.evidence_ids for s in signals)


def test_invalid_model_citation_counts_as_no_model(policy):
    bundle = _bundle([_ev("E1", "dispute")], dispute_open=True)
    with llm.use(lambda *_: {"state": "DISPUTE", "confidence": 0.9, "cited_evidence_ids": ["NOPE"],
                             "rationale": ""}):
        d = diagnose.propose(bundle, policy, NOW)
    assert (d.state, d.confidence) == (S.DISPUTE, 0.6)


def test_model_disagreement_sends_it_to_a_human(policy):
    bundle = _bundle([_ev("E1", "dispute")], dispute_open=True)
    with llm.use(lambda *_: {"state": "PAPERWORK", "confidence": 0.95, "cited_evidence_ids": ["E1"],
                             "rationale": ""}):
        d = diagnose.propose(bundle, policy, NOW)
    assert (d.state, d.confidence) == (S.DISPUTE, 0.5)
    assert d.evidence_ids == ["E1"] and d.llm_confidence == 0.95
