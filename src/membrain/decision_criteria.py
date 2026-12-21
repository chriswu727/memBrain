"""Tentative decision criteria across tasks. Only original user reports can supply evidence."""
from collections import defaultdict
from typing import NamedTuple

from . import cognition
from .experience_index import (
    FIELDS,
    REVIEW_WINDOW,
    _original,
    _scope,
    eligible_text,
    groups_for_read,
)
from .helpers import digest
from .relationship import kept_out

MAX_REPORTS = 8
MAX_OUTCOME_SOURCES = 16  # Choices plus their results. Never take a prefix of a larger group.
MAX_EXAMPLES = 3
FEEDBACK_VERSION = "decision-feedback-v1"
FEEDBACK_STATES = {"confirm": "confirmed", "limit": "conditional", "replace": "revised", "reject": "withdrawn"}


def reason_span(text, fields, quote):
    """Require one exact reason outside all three roles, including the full quoted verb."""
    if (not isinstance(quote, str) or not 1 <= len(quote) <= 60 or quote != quote.strip()
            or not any(ch.isalnum() for ch in quote)):
        return None
    start = text.find(quote)
    end = start + len(quote)
    if start < 0 or text.find(quote, start + 1) >= 0:
        return None
    if any(0 < i < len(text) and all(ch.isascii() and ch.isalnum() for ch in text[i - 1:i + 1])
           for i in (start, end)):
        return None
    for name in FIELDS:
        left, right = fields[name]
        if name == "action":
            right = fields.get("quoted_action_end", right)
        if start < right and end > left:
            return None
    return [start, end]


def _valid_reason(event, fields, span):
    if not isinstance(span, list) or len(span) != 2 or any(type(n) is not int for n in span):
        return False
    text = event["observed"]["content"]["text"]
    return (reason_span(text, fields, text[slice(*span)]) == span
            and any(segment["act"] == "direct_statement" and "span" in segment
                    and segment["span"]["start"] <= span[0] < span[1] <= segment["span"]["end"]
                    for segment in cognition.evidence_segments(event)))


def _identity(event, fields, span):
    return digest([_scope(event), event["event_id"], event["revision"], fields["group"], span])


def _proof(event, fields):
    if fields["mode"] == "feedback":
        return digest([FEEDBACK_VERSION, fields["criterion_key"], _identity(event, fields, fields["reason"]),
                       fields["stance"]])
    return digest([fields["criterion_key"], _identity(event, fields, fields["reason"]),
                   fields["stance"], fields["mode"], fields["value"], fields["action"]])


def is_root(event, fields):
    return (not fields.get("review_pair") and fields.get("stance") == "support"
            and _valid_reason(event, fields, fields.get("reason"))
            and fields.get("criterion_key") == _identity(event, fields, fields["reason"])
            and fields.get("criterion_proof") == _proof(event, fields))


def reference(proposal):
    claim = proposal.get("feedback", proposal.get("criterion"))
    return claim.get("root") if isinstance(claim, dict) else None


def valid_stance(mode, stance):
    return ((mode in ("use", "switch") and stance in ("support", "counter"))
            or (mode == "exception" and stance == "exception"))


def _root_key(root, event, proposal, checked, prior, submitted):
    if type(root) is not int or not 0 < root < event["sequence"]:
        return None
    if root in checked:
        original, basis = checked[root]
    elif root in prior and root not in submitted and proposal.get("prior_source") == prior[root][2]:
        original, basis = prior[root][:2]
    else:
        return None
    # Independence is required to establish a pattern. Its original session
    # can still supply a counterexample or a clarification.
    if is_root(original, basis) and _scope(original) == _scope(event):
        return basis["criterion_key"]


def feedback_span(text, quote):
    """An isolated fragment could omit a negation or a condition. Require the entire short statement."""
    if (not isinstance(quote, str) or not 1 <= len(quote) <= 120
            or quote not in (text, text.rstrip(".!。！")) or not any(ch.isalnum() for ch in quote)):
        return None
    return [0, len(quote)]


def _direct_feedback(event, boundaries):
    text = eligible_text(event)
    if not text or kept_out(text, boundaries):
        return None
    segments = cognition.evidence_segments(event)
    if len(segments) == 1 and segments[0]["act"] == "direct_statement":
        return text


def feedback_fields(event, claim, boundaries):
    if (not isinstance(claim, dict) or set(claim) != {"kind", "root", "quote"}
            or not isinstance(claim["kind"], str) or claim["kind"] not in FEEDBACK_STATES):
        return None
    text = _direct_feedback(event, boundaries)
    span = feedback_span(text, claim["quote"]) if text else None
    if span:
        # A separate version and event-specific group keep feedback out of task histories.
        return dict(version=FEEDBACK_VERSION, mode="feedback", stance=claim["kind"], reason=span,
                    group=digest([FEEDBACK_VERSION, event["event_id"], event["revision"]]))


def valid_feedback(event, fields, boundaries):
    span = fields.get("reason")
    if (not fields.get("criterion_key") or not isinstance(span, list) or len(span) != 2
            or any(type(i) is not int for i in span)):
        return False
    text = event["observed"]["content"]["text"]
    claim = {"kind": fields.get("stance"), "quote": text[slice(*span)], "root": None}
    expected = feedback_fields(event, claim, boundaries)
    return bool(expected and fields == dict(expected, criterion_key=fields["criterion_key"],
                                             criterion_proof=_proof(event, fields)))


def attach(checked, proposals, prior, submitted):
    """Only a direct comparison to the first supporting decision may extend the evidence."""
    for seq in sorted(checked):
        event, fields = checked[seq]
        proposal = proposals[seq]
        claim = proposal.get("criterion")
        if (not isinstance(claim, dict) or "review_pair" in fields or "same_task" in proposal
                or "same_purpose_as" in proposal or not valid_stance(fields["mode"], claim.get("stance"))):
            continue
        span = reason_span(event["observed"]["content"]["text"], fields, claim.get("quote"))
        if not _valid_reason(event, fields, span):
            continue
        if "root" not in claim:
            if claim["stance"] != "support":
                continue
            key = _identity(event, fields, span)
        else:
            key = _root_key(claim["root"], event, proposal, checked, prior, submitted)
            if not key:
                continue
        fields.update(criterion_key=key, reason=span, stance=claim["stance"])
        fields["criterion_proof"] = _proof(event, fields)


def attach_feedback(feedback, checked, proposals, prior, submitted):
    """A clarification has no tool or task of its own and cannot anchor another decision."""
    for seq, (event, fields) in feedback.items():
        proposal = proposals[seq]
        key = _root_key(reference(proposal), event, proposal, checked, prior, submitted)
        if key:
            fields["criterion_key"] = key
            fields["criterion_proof"] = _proof(event, fields)
            yield event["event_id"], fields


def classify(sources, items):
    """Reconstruct the latest explicit clarification, never resolve a dispute by counting votes."""
    if not 2 <= len(sources) <= MAX_OUTCOME_SOURCES:
        return None
    if "outcome_root" in sources[0]:
        from .choice_outcomes import classify as classify_outcomes

        return classify_outcomes(sources, items)
    if len(sources) > MAX_REPORTS or sources[0].get("stance") != "support":
        return None
    stances, choices = set(), []
    last, feedback = 0, None
    for ref in sources:
        item = items[ref["event_id"]]
        span = ref.get("reason")
        if (ref.get("automatic") or ref["sequence"] <= last or not isinstance(span, list)
                or len(span) != 2 or any(type(i) is not int for i in span)):
            return None
        last = ref["sequence"]
        quote = item["text"][slice(*span)]
        if ref["mode"] == "feedback":
            if (not isinstance(ref.get("stance"), str) or ref["stance"] not in FEEDBACK_STATES
                    or feedback_span(item["text"], quote) != span or set(FIELDS).intersection(ref)):
                return None
            feedback = ref["stance"]
            stances.clear()
            continue
        if not valid_stance(ref["mode"], ref.get("stance")) or reason_span(item["text"], ref, quote) != span:
            return None
        stances.add(ref["stance"])
        if ref["stance"] == "support":
            choices.append((item["conversation_id"], item["text"][slice(*ref["purpose"])].casefold(),
                            item["text"][slice(*ref["value"])].casefold()))
    if not any(a != x and b != y and c != z for a, b, c in choices for x, y, z in choices):
        return None
    if feedback:
        # Stances always refer to the original reason. A later disagreement reopens
        # uncertainty. Similar behavior alone cannot undo a limit or a rejection.
        if (feedback == "confirm" and "counter" in stances) or (feedback == "replace" and "support" in stances):
            return "mixed"
        return FEEDBACK_STATES[feedback]
    return "mixed" if "counter" in stances else "exception" if "exception" in stances else "recurring"


def _view(key, ids, verified):
    if not ids <= verified.keys():
        return None
    reports = sorted((verified[i] for i in ids), key=lambda r: r[0]["sequence"])
    first, basis, _ = reports[0]
    if "outcome_root" in basis:
        from .choice_outcomes import view

        return view(key, reports)
    if not is_root(first, basis):
        return None
    sources, items = [], {}
    for event, fields, _ in reports:
        if fields.get("criterion_key") != key or _scope(event) != _scope(first):
            return None
        roles = () if fields["mode"] == "feedback" else FIELDS
        if roles and (not valid_stance(fields["mode"], fields.get("stance"))
                      or not _valid_reason(event, fields, fields.get("reason"))
                      or fields.get("criterion_proof") != _proof(event, fields)):
            return None
        items[event["event_id"]] = _original(event)
        sources.append({**{k: event[k] for k in ("event_id", "revision", "sequence")},
                        **{k: fields[k] for k in (*roles, "reason", "mode", "stance")}})
    state = classify(sources, items)
    if state:
        return {"criterion_state": state, "reviewed_by_host": True, "sources": sources}


def _independent(groups):
    # A task that also has a change history cannot be counted as an independent
    # decision without explaining all of its changes. Prefer that history instead.
    return {e["event_id"]: (e, f, value) for _, _, reports in groups.values() if len(reports) == 1
            for e, f, value in reports if not f.get("automatic") and not f.get("review_pair")}


def _members(conn, params, ranked):
    """Fetch every member of each candidate, with one extra row to detect oversized groups."""
    members, ordinary = defaultdict(set), set()
    for row in conn.execute(
            "SELECT g.key,c.event_id,c.outcome FROM unnest(%s::text[]) g(key) CROSS JOIN LATERAL ("
            "SELECT event_id,experience ? 'outcome_root' AS outcome FROM memory_message_cues "
            "WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s "
            "AND experience->>'criterion_key'=g.key LIMIT %s) c", (ranked, *params, MAX_OUTCOME_SOURCES + 1)):
        members[row["key"]].add(row["event_id"])
        if not row["outcome"]:
            ordinary.add(row["key"])
    for key in ordinary:
        if len(members[key]) > MAX_REPORTS:
            del members[key]
    return members


def include_review_evidence(service, conn, principal, brain, rows, previous):
    """Recover whole bounded criteria even after feedback ages out of the mention window."""
    criteria = {row["criterion"] for row in rows if row["criterion"]}
    if not criteria:
        return {}
    members = _members(conn, service._params(principal, brain["id"]), sorted(criteria))
    missing = {i for ids in members.values() if 2 <= len(ids) <= MAX_OUTCOME_SOURCES for i in ids}
    missing.difference_update(row["document"]["event_id"] for row in rows)
    if missing:
        scopes = {_scope(row["document"]) for row in rows}
        events = service._events(conn, principal, brain, event_ids=missing, limit=len(missing))
        rows.extend({"document": event} for event in events
                    if event["sequence"] <= previous and _scope(event) in scopes)
    return members


class ReviewedOutcome(NamedTuple):
    choice: int
    text: str
    cue: str
    sequence: int
    setting: dict | None


def reviewed_outcomes(members, groups):
    """Only an intact, visible chain can supply a result to compare in another review."""
    if not members:
        return {}
    verified = _independent(groups)
    outcomes = {}
    for key, ids in members.items():
        if not 2 <= len(ids) <= MAX_OUTCOME_SOURCES or not ids <= verified.keys():
            continue
        if not all("outcome_root" in verified[i][1] for i in ids):
            continue
        if view := _view(key, ids, verified):
            results = []
            for ref in view["sources"]:
                if ref["mode"] == "outcome":
                    event, _, cue = verified[ref["event_id"]]
                    results.append(ReviewedOutcome(ref["choice"], event["observed"]["content"]["text"],
                                                   cue, ref["sequence"], ref.get("setting")))
            outcomes[key] = results
    return outcomes


def order_for_feedback(members, candidates, ranked, groups):
    """Keep a criterion correctable even when its newer members fill the handout."""
    roots = {entry[2]["criterion_key"]: entry for entry in candidates if is_root(entry[1], entry[2]) or "first_outcome" in entry[2]}
    # An old singleton still needs a matching term. Only a complete reviewed
    # group can supply a dormant root without one, after stronger task matches.
    ranked_ids = {entry[0] for entry in ranked}
    dormant = [key for key, root in roots.items() if root[0] not in ranked_ids]
    if dormant:
        verified = _independent(groups)
        for key in sorted(dormant, key=lambda k: roots[k][0], reverse=True):
            if not 2 <= len(members[key]) <= MAX_OUTCOME_SOURCES or not _view(key, members[key], verified):
                del roots[key]
            else:
                ranked.append(roots[key])
    seen = set()
    for entry in ranked:
        key = entry[2].get("criterion_key")
        if key in roots and key not in seen:
            yield roots[key]
            seen.add(key)
        if entry is not roots.get(key):
            yield entry


def examples(service, conn, principal, brain, workspace):
    """Discover complete decisions independently of keyword hits, under the same brain lock."""
    params = service._params(principal, brain["id"])
    # Limit the indexed scan before looking at original events. A singleton
    # carries no shared priority, but a recent challenge can find an old root.
    recent = conn.execute(
        "SELECT c.key, max(e.sequence) AS latest FROM ("
        "SELECT event_id,event_revision,experience->>'criterion_key' AS key FROM memory_message_cues "
        "WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND experience->>'criterion_key' IS NOT NULL "
        "ORDER BY created_at DESC,event_id LIMIT %s) c "
        "JOIN memory_events e ON e.tenant_id=%s AND e.owner_id=%s AND e.brain_id=%s "
        "AND e.id=c.event_id AND e.revision=c.event_revision AND e.is_current AND NOT e.deleted "
        "AND NOT e.suppressed AND NOT e.retired AND e.branch_id='main' "
        "AND e.document #>> '{observed,actor_ref}'='user' "
        "AND e.document #>> '{observed,workspace_ref}' IS NOT DISTINCT FROM %s::text "
        "GROUP BY c.key ORDER BY latest DESC",
        (*params, REVIEW_WINDOW, *params, workspace))
    keys = [row["key"] for row in recent]
    if not keys:
        return []
    members = _members(conn, params, keys)
    ranked = [key for key in keys if 2 <= len(members[key]) <= MAX_OUTCOME_SOURCES][:MAX_REPORTS]
    if not ranked:
        return []
    ids = set().union(*(members[key] for key in ranked))
    events = service._events(conn, principal, brain, event_ids=ids, limit=len(ids))
    rows = [{"document": event} for event in events if _scope(event) == ("user", workspace, "main")]
    groups, _ = groups_for_read(service, conn, principal, brain, rows, None, singletons=True)
    verified = _independent(groups)
    result = []
    for key in ranked:
        if view := _view(key, members[key], verified):
            originals = [_original(verified[ref["event_id"]][0]) for ref in view["sources"]]
            result.append({"criterion": view, "originals": originals})
            if len(result) == MAX_EXAMPLES:
                break
    return result


def read(service, conn, principal, brain, keys, groups, rows, remaining):
    """Require every indexed member. Fill at most one group from an explicit hit."""
    ranked = list(dict.fromkeys(keys[seq] for seq in sorted(keys, reverse=True)))[:MAX_REPORTS]
    members = _members(conn, service._params(principal, brain["id"]), ranked)
    direct = {r["document"]["event_id"] for r in rows}
    visible = _independent(groups)
    views, context = [], None
    for key in ranked:
        ids = members[key]
        if not 2 <= len(ids) <= MAX_OUTCOME_SOURCES:
            continue
        missing = ids - direct
        if not missing:
            if view := _view(key, ids, visible):
                views.append(view)
        elif 0 < len(missing) <= remaining:
            remaining = 0
            extra = service._events(conn, principal, brain, event_ids=missing, limit=len(missing))
            if len(extra) != len(missing):
                continue
            all_rows = [*rows, *({"document": event} for event in extra)]
            verified, _ = groups_for_read(service, conn, principal, brain, all_rows, None, singletons=True)
            if view := _view(key, ids, _independent(verified)):
                context = {"criterion": view, "originals": [_original(event) for event in extra]}
    return views, context
