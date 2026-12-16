"""Bind observed results to actual choices. Never derive a motive or a cause from a result."""

import json

from .experience_index import FIELDS, _original, _scope
from .helpers import DomainError, digest

VERSION = "choice-outcome-v1"
KINDS = ("benefit", "cost")
GUIDANCE = {
    "observed_benefit": "A reported benefit. Check whether the conditions apply.",
    "observed_cost": "A reported downside. Check for the same risk.",
    "repeated_benefit": "Similar benefits across independent choices. Compare the conditions.",
    "repeated_cost": "Similar downsides across independent choices. Check how to avoid them.",
    "mixed_outcomes": "Both benefits and downsides were reported. Compare the circumstances.",
}
CAUTION = "No cause or standing preference established."


def result_fields(event, claim, boundaries):
    from .decision_criteria import _direct_feedback, feedback_span

    if (not isinstance(claim, dict) or set(claim) - {"kind", "choice", "quote", "compare_to"}
            or claim.get("kind") not in KINDS or type(claim.get("choice")) is not int
            or not 0 < claim["choice"] < event["sequence"]):
        return None
    text = _direct_feedback(event, boundaries)
    span = feedback_span(text, claim.get("quote")) if text else None
    if span:
        return dict(version=VERSION, mode="outcome", reason=span, stance=claim["kind"], choice=claim["choice"],
                    group=digest([VERSION, event["event_id"], event["revision"]]))


def _key(event, fields):
    return digest([VERSION, _scope(event), event["event_id"], event["revision"], fields["group"]])


def _proof(event, fields):
    return digest([_key(event, fields), fields["criterion_key"], fields["outcome_root"], fields["mode"],
                   fields.get("choice"), fields["stance"], fields.get("reason"), *[fields.get(k) for k in FIELDS]])


def _bind(event, fields, key, root):
    fields.update(criterion_key=key, outcome_root=root)
    fields["criterion_proof"] = _proof(event, fields)


def valid_result(event, fields, boundaries):
    if not fields.get("criterion_key") or type(fields.get("outcome_root")) is not int:
        return False
    span = fields.get("reason")
    if not isinstance(span, list) or len(span) != 2 or any(type(n) is not int for n in span):
        return False
    claim = dict(quote=event["observed"]["content"]["text"][slice(*span)],
                 kind=fields.get("stance"), choice=fields.get("choice"))
    expected = result_fields(event, claim, boundaries)
    if not expected:
        return False
    _bind(event, expected, fields["criterion_key"], fields["outcome_root"])
    return expected == fields


def attach(conn, params, outcomes, checked, proposals, prior, submitted, links, result):
    """Assign only direct links. Bind old choices in the same transaction as the new cues."""
    if not outcomes:
        return
    reserved = {old_id for old_id, _, _ in links.values()}
    bound = {}

    def resolve(seq, token):
        if type(seq) is not int or not 0 < seq < current:
            return None
        if seq in checked and token not in proposal:
            choice, meta = checked[seq]
        elif seq in prior and seq not in submitted and proposal.get(token) == prior[seq][2]:
            choice, meta = prior[seq][:2]
        else:
            return None
        if (choice["event_id"] in reserved or _scope(choice) != _scope(event) or meta.get("review_pair")
                or meta.get("automatic") or meta["mode"] not in ("use", "switch")
                or ("criterion_key" in meta and "outcome_root" not in meta)):
            return None
        return choice, meta

    for current in sorted(outcomes):
        event, fields = outcomes[current]
        proposal = proposals[current]
        target = fields["choice"]
        selected = resolve(target, "prior_source")
        if not selected:
            continue
        choice, meta = selected
        claim = proposal["outcome"]
        root = meta.get("outcome_root", target)
        key = meta.get("criterion_key")
        if "compare_to" in claim:
            other = claim["compare_to"]
            anchor = resolve(other, "comparison_source")
            if (not anchor or other == target or anchor[1].get("outcome_root") != other
                    or (key and root != other)):
                continue
            root, key = other, anchor[1]["criterion_key"]
        elif "comparison_source" in proposal:
            continue
        if not key:
            key = _key(choice, meta)
        if "criterion_key" not in meta:
            if target in prior:
                bound[target] = (choice, meta)
            meta["stance"] = "choice"
            _bind(choice, meta, key, root)
        _bind(event, fields, key, root)
        result[event["event_id"]] = fields

    for choice, meta in bound.values():
        binding = {k: meta[k] for k in ("criterion_key", "outcome_root", "criterion_proof", "stance")}
        changed = conn.execute(
            "UPDATE memory_message_cues SET experience=experience || %s::jsonb "
            "WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND event_id=%s AND event_revision=%s "
            "AND experience IS NOT NULL AND NOT (experience ?| ARRAY['criterion_key','review_pair'])",
            (json.dumps(binding), *params, choice["event_id"], choice["revision"])).rowcount
        if changed != 1:
            raise DomainError("validation_failed", "The earlier choice changed before linking its result.")


def link_proof(choice, result, kind):
    """The same endpoints and outcome must travel together on the wire."""
    return digest([VERSION, [[r[k] for k in ("event_id", "revision", "sequence")] for r in (choice, result)], kind])


def classify(sources, items):
    """Multiple reports of one benefit on one occasion still count as one observation."""
    from .decision_criteria import feedback_span

    root = sources[0].get("outcome_root")
    if type(root) is not int:
        return None
    choices, seen, kinds, last = {}, set(), set(), 0
    for ref in sources:
        item = items[ref["event_id"]]
        seq, mode = ref["sequence"], ref["mode"]
        if (ref.get("automatic") or seq <= last or type(ref.get("outcome_root")) is not int
                or ref["outcome_root"] != root):
            return None
        last = seq
        if mode in ("use", "switch") and ref.get("stance") == "choice":
            choices[seq] = ref
            continue
        target, kind, span = ref.get("choice"), ref.get("stance"), ref.get("reason")
        if (mode != "outcome" or set(FIELDS).intersection(ref) or type(target) is not int
                or target not in choices or (not seen and target != root) or kind not in KINDS
                or not isinstance(span, list) or len(span) != 2 or any(type(i) is not int for i in span)
                or feedback_span(item["text"], item["text"][slice(*span)]) != span
                or ref.get("link") != link_proof(choices[target], ref, kind)):
            return None
        seen.add(target)
        kinds.add(kind)
    if not seen or seen != choices.keys():
        return None
    if len(kinds) > 1:
        return "mixed_outcomes"
    decisions = []
    for ref in choices.values():
        item = items[ref["event_id"]]
        decisions.append((item["conversation_id"], item["text"][slice(*ref["purpose"])].casefold(),
                          item["text"][slice(*ref["value"])].casefold()))
    independent = any(a != x and b != y and c != z for a, b, c in decisions for x, y, z in decisions)
    return ("repeated_" if independent else "observed_") + next(iter(kinds))


def view(key, reports):
    sources, items, choices = [], {}, {}
    for event, fields, _ in reports:
        if (fields.get("criterion_key") != key or _scope(event) != _scope(reports[0][0])
                or "outcome_root" not in fields or "stance" not in fields
                or fields.get("criterion_proof") != _proof(event, fields)):
            return None
        ref = {k: event[k] for k in ("event_id", "revision", "sequence")}
        ref.update({k: fields[k] for k in ("mode", "stance", "outcome_root")})
        if fields["mode"] == "outcome":
            target = fields["choice"]
            if target not in choices:
                return None
            ref.update(choice=target, reason=fields["reason"], link=link_proof(choices[target], ref, fields["stance"]))
        else:
            if event["sequence"] == fields["outcome_root"] and _key(event, fields) != key:
                return None
            ref.update({k: fields[k] for k in FIELDS})
            choices[event["sequence"]] = ref
        items[event["event_id"]] = _original(event)
        sources.append(ref)
    state = classify(sources, items)
    if state:
        return {"criterion_state": state, "reviewed_by_host": True, "sources": sources}
