"""Tentative decision criteria across tasks. Only original user reports can supply evidence."""
from collections import defaultdict

from . import cognition
from .experience_index import FIELDS, REVIEW_WINDOW, _original, _scope, groups_for_read
from .helpers import digest

MAX_REPORTS = 8
MAX_EXAMPLES = 3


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
    return digest([fields["criterion_key"], _identity(event, fields, fields["reason"]),
                   fields["stance"], fields["mode"], fields["value"], fields["action"]])


def is_root(event, fields):
    return (not fields.get("review_pair") and fields.get("stance") == "support"
            and _valid_reason(event, fields, fields.get("reason"))
            and fields.get("criterion_key") == _identity(event, fields, fields["reason"])
            and fields.get("criterion_proof") == _proof(event, fields))


def reference(proposal):
    claim = proposal.get("criterion")
    return claim.get("root") if isinstance(claim, dict) else None


def valid_stance(mode, stance):
    return ((mode in ("use", "switch") and stance in ("support", "counter"))
            or (mode == "exception" and stance == "exception"))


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
            root = claim["root"]
            if type(root) is not int or root >= seq:
                continue
            if root in checked:
                original, basis = checked[root]
            elif root in prior and root not in submitted and proposal.get("prior_source") == prior[root][2]:
                original, basis = prior[root][:2]
            else:
                continue
            # Independence is required to establish a pattern. A counterexample
            # can still qualify it in the very session that supplied the root.
            if not is_root(original, basis) or _scope(original) != _scope(event):
                continue
            key = basis["criterion_key"]
        fields.update(criterion_key=key, reason=span, stance=claim["stance"])
        fields["criterion_proof"] = _proof(event, fields)


def classify(sources, items):
    """Use only displayed originals. A counterexample cannot be outvoted by more reports."""
    if not 2 <= len(sources) <= MAX_REPORTS or sources[0].get("stance") != "support":
        return None
    stances, choices = set(), []
    last = 0
    for ref in sources:
        item = items[ref["event_id"]]
        span = ref.get("reason")
        if (ref.get("automatic") or not valid_stance(ref["mode"], ref.get("stance"))
                or not isinstance(span, list) or len(span) != 2 or any(type(i) is not int for i in span)
                or reason_span(item["text"], ref, item["text"][slice(*span)]) != span
                or ref["sequence"] <= last):
            return None
        last = ref["sequence"]
        stances.add(ref["stance"])
        if ref["stance"] == "support":
            choices.append((item["conversation_id"], item["text"][slice(*ref["purpose"])].casefold(),
                            item["text"][slice(*ref["value"])].casefold()))
    if not any(a != x and b != y and c != z for a, b, c in choices for x, y, z in choices):
        return None
    return "mixed" if "counter" in stances else "exception" if "exception" in stances else "recurring"


def _view(key, ids, verified):
    if not ids <= verified.keys():
        return None
    reports = sorted((verified[i] for i in ids), key=lambda r: r[0]["sequence"])
    first, basis, _ = reports[0]
    if not is_root(first, basis):
        return None
    sources, items = [], {}
    for event, fields, _ in reports:
        if (fields.get("criterion_key") != key or _scope(event) != _scope(first)
                or not valid_stance(fields["mode"], fields.get("stance"))
                or not _valid_reason(event, fields, fields.get("reason"))
                or fields.get("criterion_proof") != _proof(event, fields)):
            return None
        items[event["event_id"]] = _original(event)
        sources.append({**{k: event[k] for k in ("event_id", "revision", "sequence")},
                        **{k: fields[k] for k in (*FIELDS, "reason", "mode", "stance")}})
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
    members = defaultdict(set)
    for row in conn.execute(
            "SELECT g.key,c.event_id FROM unnest(%s::text[]) g(key) CROSS JOIN LATERAL ("
            "SELECT event_id FROM memory_message_cues WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s "
            "AND experience->>'criterion_key'=g.key LIMIT %s) c", (ranked, *params, MAX_REPORTS + 1)):
        members[row["key"]].add(row["event_id"])
    return members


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
    ranked = [key for key in keys if 2 <= len(members[key]) <= MAX_REPORTS][:MAX_REPORTS]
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
        if not 2 <= len(ids) <= MAX_REPORTS:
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
