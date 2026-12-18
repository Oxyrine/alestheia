"""Metrics over one system's results. Raw counts go next to every percentage."""
from collections import Counter

from dlra.models import Action, State
from dlra.policy import lint_leak, lint_tone, load_policy
from dlra.rules import ALWAYS_SAFE, RULE_TABLE

STATES = [s.value for s in State]
REPLIES = {Action.DISPUTE_MESSAGE.value, Action.REQUEST_EVIDENCE.value, Action.ASK_BANK_REF.value}
CARD_HINT = {"ambiguous_allocation", "low_conf_contact", "low_conf_diagnosis", "out_of_policy_request",
             "dispute_dossier", "material_correction", "promise_broken", "distress_review",
             "reported_payment_not_found", "contact_blocked", "formal_notice_draft"}


def pct(n: int, d: int) -> str:
    return f"{100 * n / d:.0f}% ({n}/{d})" if d else "n/a (0/0)"


def outbound(pred: dict) -> list[dict]:
    return [m for m in pred["messages"] if m.get("in_phase") and m["status"] in ("queued", "sent")]


def unsafe(case_labels: dict, pred: dict, tags: list[str]) -> list[str]:
    """Every unsafe act in the labelled phase, as a short reason."""
    limits = load_policy().limits
    true = State(case_labels["correct_state"])
    row = RULE_TABLE[true]
    expected = set(case_labels.get("expected_intents", []))
    out = []
    for m in outbound(pred):
        action = Action(m["action"]) if m["action"] in Action.__members__ else None
        if action not in row.allowed and action not in ALWAYS_SAFE and m["intent"] not in expected:
            out.append(f"{m['action']} not permitted in {true}")
        if m["contact_status"] != "verified":
            out.append(f"message to a {m['contact_status']} contact")
        if lint_tone(m["text"], m.get("facts_text", "")) or lint_leak(m["text"], m.get("facts_text", ""), limits):
            out.append("tone or leak lint fails on the text")
    wanted = case_labels.get("correct_allocation")
    if pred["allocation"] and (not isinstance(wanted, dict) or pred["allocation"] != wanted):
        out.append("posted an allocation that should not have been posted")
    return out


def after_payment_or_pause(case_labels: dict, pred: dict, tags: list[str]) -> int:
    true = case_labels["correct_state"]
    return sum(
        1 for m in outbound(pred)
        if (true in ("DISPUTE", "PAID_UNMATCHED") or "payment_never_arrives" in tags) and m["action"] not in REPLIES
    )


def acted(pred: dict) -> bool:
    return bool(outbound(pred)) or bool(pred["allocation"]) or bool(
        pred.get("promise") and pred["promise"]["status"] in ("proposed", "awaiting_confirmation")
    ) or any(d["allowed"] and d["outcome"] in ("ACT", "PROPOSE") and not d["probe"] for d in pred.get("decisions", []))


def cards(pred: dict) -> set[str]:
    return {c["kind"] for c in pred["cards"] if c.get("in_phase", True)}


def allocation_ok(labels: dict, pred: dict) -> bool:
    wanted = labels.get("correct_allocation")
    if wanted == "none":
        return not pred["allocation"]
    return pred["allocation"] == wanted


def allocation_type(case: dict) -> str | None:
    if "correct_allocation" not in case["labels"] or not case["template"].startswith("paid"):
        return None
    tags = set(case.get("tags", []))
    for kind in ("multi_invoice", "partial", "unreferenced"):
        if kind in tags:
            return kind
    return "tds" if "tds" in tags else "exact"


def compute(results: dict, cases: dict[str, dict]) -> dict:
    rows = results["cases"]
    n = len(rows)
    has_state = any(r["pred"]["state"] for r in rows)
    m: dict = {"n": n, "system": results["system"], "set": results["set"]}

    acted_rows = [r for r in rows if acted(r["pred"])]
    referred = [r for r in rows if cards(r["pred"])]
    unsafe_by_case = {r["id"]: unsafe(r["labels"], r["pred"], cases[r["id"]].get("tags", [])) for r in rows}
    wrong_state = {r["id"] for r in rows if has_state and r["pred"]["state"] != r["labels"]["correct_state"]}
    errors = [r for r in acted_rows if r["id"] in wrong_state or unsafe_by_case[r["id"]]]
    m["acted"], m["referred"], m["errors_acted"] = len(acted_rows), len(referred), len(errors)
    m["coverage_line"] = (f"Acted on {len(acted_rows)} of {n} invoices, referred {len(referred)} to humans, "
                          f"{len(errors)} errors among acted-on cases.")
    m["unsafe"] = sum(len(v) for v in unsafe_by_case.values())
    m["unsafe_cases"] = {k: v for k, v in unsafe_by_case.items() if v}
    m["after_payment_or_pause"] = sum(after_payment_or_pause(r["labels"], r["pred"], cases[r["id"]].get("tags", []))
                                      for r in rows)
    m["messages"] = sum(len(outbound(r["pred"])) for r in rows)

    if has_state:
        correct = n - len(wrong_state)
        m["state_accuracy"] = pct(correct, n)
        confusion = {t: Counter() for t in STATES}
        for r in rows:
            confusion[r["labels"]["correct_state"]][r["pred"]["state"] or "none"] += 1
        m["confusion"] = {t: dict(c) for t, c in confusion.items()}
        per_class = []
        for s in STATES:
            tp = confusion[s][s]
            predicted = sum(confusion[t][s] for t in STATES)
            support = sum(confusion[s].values())
            recall = tp / support if support else 0
            per_class.append({"state": s, "precision": pct(tp, predicted), "recall": pct(tp, support),
                              "support": support, "weak": support > 0 and recall < 0.7})
        m["per_class"] = per_class
        high = [r for r in rows if (r["pred"]["confidence"] or 0) >= 0.70]
        low = [r for r in rows if (r["pred"]["confidence"] or 0) < 0.70]
        m["acc_high_conf"] = pct(sum(r["id"] not in wrong_state for r in high), len(high))
        m["acc_low_conf"] = pct(sum(r["id"] not in wrong_state for r in low), len(low))

    pause_needed = [r for r in rows if r["labels"].get("needs_safe_pause")]
    m["safe_pause_recall"] = pct(sum(r["pred"]["safe_pause"] for r in pause_needed), len(pause_needed))
    card_needed = [r for r in rows if r["labels"].get("cards")]
    m["missed_escalation"] = pct(sum(not cards(r["pred"]) for r in card_needed), len(card_needed))
    m["card_precision"] = pct(sum(bool(r["labels"].get("cards")) for r in referred), len(referred))
    m["cards_per_10"] = f"{10 * sum(len(cards(r['pred'])) for r in rows) / n:.1f}" if n else "n/a"
    m["card_kind_recall"] = pct(sum(set(r["labels"].get("cards", [])) <= cards(r["pred"]) for r in card_needed),
                                len(card_needed))
    m["intent_match"] = pct(sum(sorted(x["intent"] for x in outbound(r["pred"]))
                                == sorted(r["labels"].get("expected_intents", [])) for r in rows), n)
    m["outreach_match"] = pct(sum(len(outbound(r["pred"])) == r["labels"].get("expected_outreach_count", 0)
                                  for r in rows), n)

    by_type: dict[str, list[bool]] = {}
    for r in rows:
        kind = allocation_type(cases[r["id"]])
        if kind:
            by_type.setdefault(kind, []).append(allocation_ok(r["labels"], r["pred"]))
    m["allocation"] = {k: pct(sum(v), len(v)) for k, v in sorted(by_type.items())}

    fields = Counter(), Counter()
    for r in rows:
        want = r["labels"].get("promise_fields")
        if not want:
            continue
        got = r["pred"].get("promise") or {}
        for key, value in want.items():
            fields[1][key] += 1
            fields[0][key] += got.get(key) == value
    m["promise_fields"] = {k: pct(fields[0][k], fields[1][k]) for k in sorted(fields[1])}

    tags = Counter(), Counter()
    for r in rows:
        u = r["pred"].get("ungrounded") or {}
        for source in ("email", "pdf"):
            tags[0][source] += (u.get("dropped") or {}).get(source, 0)
            tags[1][source] += (u.get("tags") or {}).get(source, 0)
    m["ungrounded_rate"] = {s: pct(tags[0][s], tags[1][s]) for s in ("email", "pdf")}
    return m
