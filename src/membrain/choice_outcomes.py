"""Bind observed results to actual choices. Never derive a motive or a cause from a result."""

import json
from typing import NamedTuple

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


def _setting(text, claim, seq):
    """Store only a span in the verified result and a direct reference to the first such result."""
    if not isinstance(claim, dict) or set(claim) - {"quote", "same_as"}:
        return None
    root = claim.get("same_as", seq)
    quote = claim.get("quote")
    if (type(root) is not int or root < 1 or ("same_as" in claim and root >= seq)
            or not isinstance(quote, str) or not 1 <= len(quote) <= 60 or quote.strip() != quote
            or not any(c.isalnum() for c in quote)):
        return None
    start = text.find(quote)
    end = start + len(quote)
    if start < 0 or text.find(quote, start + 1) >= 0:
        return None
    if any(0 < i < len(text) and all(c.isascii() and c.isalnum() for c in text[i - 1:i + 1])
           for i in (start, end)):
        return None
    return {"span": [start, end], "root": root}


def _condition(text, setting, seq):
    if not isinstance(setting, dict) or type(setting.get("root")) is not int:
        return None
    span = setting.get("span")
    if not isinstance(span, list) or len(span) != 2 or any(type(i) is not int for i in span):
        return None
    claim = {"quote": text[slice(*span)]}
    if setting["root"] != seq:
        claim["same_as"] = setting["root"]
    return claim if _setting(text, claim, seq) == setting else None


def _valid_prediction(prediction, setting, choice):
    return (isinstance(prediction, dict) and set(prediction) == {"through", "direction", "via"}
            and prediction["direction"] in KINDS and prediction["via"] in ("use_history", "use_current", "use_target")
            and type(prediction["through"]) is int and setting and setting["root"] <= prediction["through"] < choice)


def result_fields(event, claim, boundaries):
    from .decision_criteria import _direct_feedback, feedback_span

    if (not isinstance(claim, dict) or set(claim) - {"kind", "choice", "quote", "compare_to", "condition", "prediction"}
            or claim.get("kind") not in KINDS or type(claim.get("choice")) is not int
            or not 0 < claim["choice"] < event["sequence"]):
        return None
    text = _direct_feedback(event, boundaries)
    span = feedback_span(text, claim.get("quote")) if text else None
    if span:
        fields = dict(version=VERSION, mode="outcome", reason=span, stance=claim["kind"], choice=claim["choice"],
                      group=digest([VERSION, event["event_id"], event["revision"]]))
        if "condition" in claim:
            if not (setting := _setting(claim["quote"], claim["condition"], event["sequence"])):
                return None
            fields["setting"] = setting
        if "prediction" in claim:
            if not _valid_prediction(claim["prediction"], fields.get("setting"), claim["choice"]):
                return None
            fields["prediction"] = claim["prediction"]
        return fields


def _key(event, fields):
    return digest([VERSION, _scope(event), event["event_id"], event["revision"], fields["group"]])


def _proof(event, fields):
    return digest([_key(event, fields), fields["criterion_key"], fields["outcome_root"], fields["mode"],
                   fields.get("choice"), fields["stance"], fields.get("reason"), *[fields.get(k) for k in FIELDS],
                   *([fields["setting"]] if "setting" in fields else []),
                   *([fields["prediction"]] if "prediction" in fields else [])])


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
    if "setting" in fields:
        claim["condition"] = _condition(claim["quote"], fields["setting"], event["sequence"])
    if "prediction" in fields:
        claim["prediction"] = fields["prediction"]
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
    bound, settings = {}, {}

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
        if "setting" in fields:
            first = fields["setting"]["root"]
            # The comparison or target token already binds the entire earlier
            # group. Never let a condition join two different effects or form a chain.
            if first == current:
                settings[current] = key
            elif settings.get(first) != key:
                if root not in prior or first not in prior[root][1].get("setting_roots", ()):
                    continue
        if "prediction" in fields and (root not in prior or "compare_to" not in claim
                                       or fields["setting"]["root"] not in prior[root][1].get("setting_roots", ())):
            continue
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
    return digest([VERSION, [[r[k] for k in ("event_id", "revision", "sequence")] for r in (choice, result)], kind,
                   *([result["setting"]] if "setting" in result else []),
                   *([result["prediction"]] if "prediction" in result else [])])


def classify(sources, items):
    """Multiple reports of one benefit on one occasion still count as one observation."""
    from .decision_criteria import feedback_span

    root = sources[0].get("outcome_root")
    if type(root) is not int:
        return None
    choices, seen, kinds, settings, last = {}, set(), set(), set(), 0
    for ref in sources:
        item = items[ref["event_id"]]
        seq, mode = ref["sequence"], ref["mode"]
        if (ref.get("automatic") or seq <= last or type(ref.get("outcome_root")) is not int
                or ref["outcome_root"] != root):
            return None
        last = seq
        if mode in ("use", "switch") and ref.get("stance") == "choice":
            if "setting" in ref or "prediction" in ref:
                return None
            choices[seq] = ref
            continue
        target, kind, span = ref.get("choice"), ref.get("stance"), ref.get("reason")
        if (mode != "outcome" or set(FIELDS).intersection(ref) or type(target) is not int
                or target not in choices or (not seen and target != root) or kind not in KINDS
                or not isinstance(span, list) or len(span) != 2 or any(type(i) is not int for i in span)
                or feedback_span(item["text"], item["text"][slice(*span)]) != span
                or ref.get("link") != link_proof(choices[target], ref, kind)):
            return None
        if "setting" in ref:
            condition = _condition(item["text"][slice(*span)], ref["setting"], seq)
            if not condition or ("same_as" in condition and condition["same_as"] not in settings):
                return None
            if "same_as" not in condition:
                settings.add(seq)
        if "prediction" in ref and not _valid_prediction(ref["prediction"], ref.get("setting"), target):
            return None
        seen.add(target)
        kinds.add(kind)
    if not seen or seen != choices.keys():
        return None
    if len(kinds) > 1:
        return "mixed_outcomes"
    return ("repeated_" if _independent(choices.values(), items) else "observed_") + next(iter(kinds))


def _independent(choices, items):
    decisions = []
    for ref in choices:
        item = items[ref["event_id"]]
        decisions.append((item["conversation_id"], item["text"][slice(*ref["purpose"])].casefold(),
                          item["text"][slice(*ref["value"])].casefold()))
    return any(a != x and b != y and c != z for a, b, c in decisions for x, y, z in decisions)


def _after_dispute(reports):
    """Consider only choices made after the first conflict and the last contrary report."""
    latest = reports[-1]["stance"]
    conflict = next(r["sequence"] for r in reports if r["stance"] != reports[0]["stance"])
    contrary = max(r["sequence"] for r in reports if r["stance"] != latest)
    # A delayed report can stop transfer. It cannot turn an old trial into a new one.
    return latest, {r["choice"] for r in reports if r["choice"] > max(conflict, contrary)}


class Lessons(NamedTuple):
    guidance: str
    labels: dict
    checks: list[dict]


def lessons(sources, items):
    """Derive scoped advice from verified witnesses on every read. Never count mentions as trials."""
    choices = {r["sequence"]: r for r in sources if r["mode"] != "outcome"}
    buckets, labels, phrases = {}, {}, {}
    for ref in sources:
        if ref["mode"] != "outcome":
            continue
        root = ref.get("setting", {}).get("root")
        if root is not None:
            labels.setdefault(root, f"S{len(labels) + 1}")
            text = items[ref["event_id"]]["text"]
            phrases.setdefault(root, set()).add(text[slice(*ref["setting"]["span"])].casefold())
        buckets.setdefault(root, {}).setdefault(ref["stance"], set()).add(ref["choice"])
    unknown = buckets.pop(None, {})
    if not buckets:
        # Legacy histories still carry the choice/result links. If a repeated
        # observation has a counterexample, call out the risk of relying on it.
        if len(unknown) == 2:
            repeated = [kind for kind, targets in unknown.items()
                        if _independent((choices[t] for t in targets), items)]
            if repeated:
                guidance = ("Both benefits and downsides were reported. Repeated " + " and ".join(repeated)
                            + " evidence has counterexamples. Suspend transfer until the conditions are clear. "
                            + CAUTION)
                return Lessons(guidance, labels, [])
        return None
    advice, checks = [], []
    for root, sides in buckets.items():
        disputed = len(sides) > 1
        if disputed:
            kind, targets = _after_dispute([r for r in sources if r.get("setting", {}).get("root") == root])
        else:
            kind, targets = next(iter(sides.items()))
        # Equal wording cannot prove equivalence, but a contrary result
        # with the same wording is enough to question a separate grouping.
        overlaps = any(phrases[root] & phrases[k] and other.keys() - {kind}
                       for k, other in buckets.items() if k != root)
        check = {"setting": labels[root], "confidence": "limited"}
        if overlaps:
            check["basis"] = "overlap"
            summary = "overlapping counterevidence. Check applicability first"
        elif unknown.keys() - {kind}:
            check["basis"] = "unscoped_counterexample"
            summary = "Unscoped counterevidence. Check applicability first"
        elif _independent((choices[t] for t in targets), items):
            if disputed:
                check.update(confidence="tentative", basis="previous_conflict", direction=kind)
                summary = f"recent {kind} after conflicting results. Verify against current evidence before applying"
            else:
                check.update(confidence="supported", basis="independent_choices", direction=kind)
                summary = ("recurring benefit. Consider if applicable" if kind == "benefit"
                           else "recurring cost. Prefer a safeguard if applicable")
        elif disputed:
            check["basis"] = "conflict"
            summary = "conflicting results. Suspend transfer and check what differed"
        else:
            check["basis"] = "insufficient_trials"
            summary = f"{kind} lacks independent confirmation. Check before relying on it"
        from .prediction_feedback import feedback

        reports = [r for r in sources if r.get("setting", {}).get("root") == root]
        summary = feedback(reports, choices, items, check, summary)
        checks.append(check)
        advice.append(f"{labels[root]}: {summary}.")
    guidance = ("Within this example, match conditions before transfer. If they overlap or are unclear, check first. "
                + " ".join(advice) + " " + CAUTION)
    return Lessons(guidance, labels, checks)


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
            if "setting" in fields:
                ref["setting"] = fields["setting"]
            if "prediction" in fields:
                ref["prediction"] = fields["prediction"]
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
