"""Disposable interpretations of the user's own choices, from literal reports or the host.

Literal spans verify the words, not their interpretation. Never promote these hints into facts.
"""
from collections import Counter, defaultdict

from . import cognition
from .choices import (
    argument_text,
    attributed_request,
    choice,
    report,
    report_spans,
    review_candidate,
)
from .helpers import digest
from .note_lineage import overruled_messages
from .privacy import CONTACT_MARK, NUMBER_MARK, PRIVATE_MARK, SECRET_MARK, scrub
from .relationship import _boundary_view, _state, kept_out

FIELDS = ("purpose", "action", "value")
MODES = ("use", "switch", "stop", "exception")
MAX_REPORT = 600  # The unabridged default host handout.
VERSION = 1
RECENT_EVENTS = 128


def source_key(params, event_id, sequence):
    """Bind a cue-only handout to the original without retaining any text in the host."""
    return digest([*params, event_id, sequence])


def review_token(brain):
    return {key: brain[key] for key in ("scope_generation", "recording_revision")}


def eligible_text(event):
    """Source checks common to the handout, write and read. Policy is checked again under the lock."""
    from .host import is_command

    observed, scope = event["observed"], event["scope"]
    text = observed["content"].get("text")
    if (event["origin"] != "user_statement" or observed["actor_role"] != "user"
            or observed["event_kind"] != "message" or observed["delivery_state"] != "received"
            or observed["content"]["media_type"] != "text/plain" or observed.get("parent_source_event_keys")
            or observed.get("source_references") or observed["producer_ref"].startswith("membrain-import:")
            or observed["producer_ref"] in ("membrain-memory-page", "archive-import")
            or scope["visibility"] != "private" or not scope.get("conversation_id")
            or scope["conversation_id"].startswith("membrain-") or not text or len(text) > MAX_REPORT
            or text != " ".join(text.split()) or scrub(text) != text or is_command(text) or attributed_request(text)
            or any(mark in text for mark in (CONTACT_MARK, NUMBER_MARK, PRIVATE_MARK, SECRET_MARK))
            or cognition._world(observed, text) != "real_world"):
        return None
    return text


def _evidence(event, boundaries, proposal):
    text = eligible_text(event)
    if not text or kept_out(text, boundaries) or not isinstance(proposal.get("purpose"), str):
        return None
    # Locate all three roles together. A repeated value in surrounding prose
    # is fine, but another mention of the purpose can contradict the chosen sentence.
    result = None
    for part in cognition.evidence_segments(event):
        if part["act"] != "direct_statement" or "span" not in part:
            return None
        start = part["span"]["start"]
        sentence = text[start:part["span"]["end"]]
        if not (spans := report_spans(sentence, proposal)):
            if proposal["purpose"].casefold() in sentence.casefold():
                return None
            continue
        if result:
            return None
        # Check the matched sentence even when the whole message is not a literal choice.
        literal = choice(sentence)
        if literal and (literal.preference or literal.mode != proposal["mode"]):
            return None
        if reading := report(sentence):
            # The host can separate the activity and tool from incidental context.
            # A refinement must stay inside each original role, including the NEW
            # choice on a switch. Never move words between roles.
            bounds = report_spans(sentence, reading)
            for key, (left, right) in spans.items():
                start_of_role, end_of_role = bounds[key]
                if start_of_role <= left < right <= end_of_role:
                    continue
                # A full verb phrase may include the connector before the next
                # argument. Keep only the verified predicate, never any part of
                # another role. The message and mode have already been checked.
                if key == "action":
                    if left != start_of_role or any(left < bounds[k][1] and right > bounds[k][0]
                                                    for k in ("purpose", "value")):
                        return None
                # A full argument may include an article the literal reader omitted.
                elif right != end_of_role or argument_text(sentence[left:right]) != reading[key]:
                    return None
                spans[key] = bounds[key]
        elif literal and literal.value != proposal["value"]:
            return None
        result = {name: [start + left, start + right] for name, (left, right) in spans.items()}
    return result


def _scope(event):
    observed = event["observed"]
    return observed["actor_ref"], observed.get("workspace_ref"), event["scope"].get("branch_id")


def _key(event, purpose):
    return digest([*_scope(event), purpose.casefold()])


def _protected(conn, params, keys):
    """A hidden, erased or sensitive dependent note must not become a source of new hints."""
    from .notes import NOTES_CONVERSATION

    return {r["input_event_id"] for r in conn.execute(
        "SELECT DISTINCT d.input_event_id FROM memory_event_dependencies d JOIN memory_events n "
        "ON n.tenant_id=d.tenant_id AND n.owner_id=d.owner_id AND n.brain_id=d.brain_id AND n.id=d.output_event_id "
        "WHERE d.tenant_id=%s AND d.owner_id=%s AND d.brain_id=%s AND d.input_event_id=ANY(%s::text[]) "
        "AND n.conversation_id=%s AND (n.deleted OR n.suppressed OR n.retired OR n.document IS NULL "
        "OR position('sensitive' in split_part(n.document #>> '{observed,content,text}',']',1))>0)",
        (*params, sorted(keys), NOTES_CONVERSATION))}


def _reviewable(service, conn, principal, brain, by_sequence, keys, previous):
    """Verify the original source and recording authority under the cue write lock."""
    if not keys:
        return
    params = service._params(principal, brain["id"])
    keys = keys - _protected(conn, params, keys)
    boundaries = _boundary_view(_state(service, conn, principal, brain["id"]))
    if not keys:
        return
    for event in service._events(conn, principal, brain, event_ids=sorted(keys), limit=len(keys)):
        proposal = by_sequence.get(event["sequence"])
        if not proposal or event["sequence"] <= previous:
            continue
        if any(type(proposal.get(k)) is not int or proposal[k] != v for k, v in review_token(brain).items()):
            continue
        if "source" in proposal:
            source = source_key(params, event["event_id"], event["sequence"])
            allowed = {"source", "confirmation", "semantic", *review_token(brain)}
            if proposal["source"] != source or set(proposal) - allowed:
                continue
            if "semantic" in proposal and ("confirmation" in proposal or type(proposal["semantic"]) is not bool):
                continue
        elif "semantic" in proposal or "confirmation" in proposal:
            continue
        yield event, proposal, boundaries


def prior_reports(service, conn, principal, brain, fresh, through, *, previous=None):
    """Read-only comparison candidates for one bounded review, never additional pending messages."""
    params = service._params(principal, brain["id"])
    if not fresh:
        return {}
    if previous is None:
        cursor = conn.execute(
            "SELECT reviewed_through_sequence AS seq FROM memory_cue_progress "
            "WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s", params).fetchone()
        previous = cursor["seq"] if cursor else 0
    if not previous or not through or previous >= through:
        return {}
    boundaries = _boundary_view(_state(service, conn, principal, brain["id"]))
    protected = _protected(conn, params, [event["event_id"] for event in fresh])
    conversations = defaultdict(set)
    for event in fresh:
        if (event["event_id"] not in protected and (text := eligible_text(event))
                and not kept_out(text, boundaries)):
            conversations[_scope(event)].add(event["scope"]["conversation_id"])
    if not conversations:
        return {}
    rows = conn.execute(
        "SELECT e.document FROM memory_events e JOIN memory_message_cues c "
        "ON (c.tenant_id,c.owner_id,c.brain_id,c.event_id,c.event_revision)="
        "(e.tenant_id,e.owner_id,e.brain_id,e.id,e.revision) "
        "WHERE e.tenant_id=%s AND e.owner_id=%s AND e.brain_id=%s AND e.sequence>%s AND e.sequence<=%s "
        "AND e.is_current AND NOT e.deleted AND NOT e.suppressed AND NOT e.retired AND e.document IS NOT NULL "
        "AND c.experience IS NOT NULL AND NOT (c.experience ?| ARRAY['automatic','review_pair']) "
        "AND c.experience->>'mode' IN ('use','switch','stop') ORDER BY e.sequence DESC LIMIT 12",
        (*params, max(0, previous - RECENT_EVENTS), previous)).fetchall()
    rows = [row for row in rows if conversations.get(_scope(row["document"]), set())
            - {row["document"]["scope"]["conversation_id"]}]
    if not rows:
        return {}
    groups, _ = groups_for_read(service, conn, principal, brain, rows, None, singletons=True)
    result = {}
    for _, _, reports in groups.values():
        if len(reports) != 1:
            continue
        event, fields, _ = reports[0]
        result[event["sequence"]] = event, fields
    offered = {}
    for seq in sorted(result, reverse=True):
        event, fields = result[seq]
        # A number alone cannot identify a prior endpoint. Invalidate on a different
        # brain, review horizon, revision, recording interval or scope generation.
        token = digest([*params, previous, through, review_token(brain), event["event_id"], event["revision"], seq])
        offered[seq] = event, fields, token
    return offered


def prepare(service, conn, principal, brain, by_sequence, keys, previous, through, submitted):
    """Recheck original event, revision and policy under the write lock after cue preparation."""
    result, checked = {}, {}
    for event, proposal, boundaries in _reviewable(service, conn, principal, brain, by_sequence, keys, previous):
        automatic = "source" in proposal and "confirmation" not in proposal
        if automatic:
            # Legacy semantic requests are compatible only with the literal fallback.
            proposal = report(event["observed"]["content"].get("text"))
        elif "source" in proposal:
            text = eligible_text(event)
            candidate = review_candidate(text) if text else None
            if not candidate or proposal["confirmation"] != digest([proposal["source"], candidate]):
                continue
            proposal = candidate
        if not proposal or proposal.get("mode") not in MODES:
            continue
        spans = _evidence(event, boundaries, proposal)
        if spans:
            purpose = event["observed"]["content"]["text"][slice(*spans["purpose"])]
            result[event["event_id"]] = {
                "version": VERSION, "mode": proposal["mode"], "group": _key(event, purpose), **spans,
                **({"automatic": True} if automatic else {})}
            if "source" not in by_sequence[event["sequence"]]:
                checked[event["sequence"]] = event, result[event["event_id"]]
    prior = {}
    if any(type(by_sequence[s].get("same_purpose_as")) is int
           and 0 < by_sequence[s]["same_purpose_as"] <= previous for s in checked):
        prior = prior_reports(service, conn, principal, brain, [event for event, _ in checked.values()],
                              through, previous=previous)
    updates = _link_reviewed(checked, by_sequence, prior, submitted)
    return result, updates


def _link_reviewed(checked, proposals, prior, submitted):
    """Bind one independently reviewed pair, never an alias or transitive cluster."""
    edges = []
    for newer in checked:
        older = proposals[newer].get("same_purpose_as")
        if type(older) is not int or older >= newer:
            continue
        if older in checked or (older in prior and older not in submitted
                                and proposals[newer].get("prior_source") == prior[older][2]):
            edges.append((older, newer))
    counts = Counter(key for edge in edges for key in edge)
    updates = {}
    for left, right in edges:
        if counts[left] != 1 or counts[right] != 1:
            continue
        a, old = checked[left] if left in checked else prior[left][:2]
        b, new = checked[right]
        if (_scope(a) != _scope(b) or a["scope"]["conversation_id"] == b["scope"]["conversation_id"]
                or old["group"] == new["group"] or "exception" in (old["mode"], new["mode"])):
            continue
        # A surviving half cannot name, retrieve or stand in for a removed message.
        pair = digest([[event["event_id"], event["revision"]] for event in (a, b)])
        new["review_pair"] = pair
        if left in checked:
            old["review_pair"] = pair
        else:
            updates[b["event_id"]] = a["event_id"], a["revision"], pair
    return updates


def finish_pair(conn, params, update):
    """Only after the new row was written. A failed compare-and-set rolls back both endpoints."""
    from .helpers import DomainError

    old_id, revision, pair = update
    changed = conn.execute(
        "UPDATE memory_message_cues SET experience=experience || jsonb_build_object('review_pair',%s::text) "
        "WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND event_id=%s AND event_revision=%s "
        "AND experience IS NOT NULL AND NOT (experience ? 'review_pair')",
        (pair, *params, old_id, revision)).rowcount
    if changed != 1:
        raise DomainError("validation_failed", "The earlier experience changed before linking.")


def _evolution(ordered):
    """Reconstruct changes from current sources in sequence order. Never persist the projection."""
    seen, support = set(), set()
    previous = anchor = stop_session = None
    conflict = exception = matched_stop = stopped = False
    changes = []
    for event, fields, value in ordered:
        mode = fields["mode"]
        conversation = event["scope"]["conversation_id"]
        if mode == "exception":
            exception = True
        else:
            seen.add(conversation)
            if anchor is None or mode in ("switch", "stop"):
                support.clear()
                anchor = value
                conflict = exception = False
                stop_session = conversation if mode == "stop" else None
                matched_stop = mode == "stop" and previous == value
            stopped = mode == "stop"
            conflict |= anchor != value
            support.add(conversation)
            if not stopped:
                previous = value

        if len(seen) < 2:
            continue
        # A stop supplies no support for renewed use. A report in the stop's
        # own conversation cannot independently corroborate a return either.
        count = len(support) - int(stop_session is not None)
        if stopped and matched_stop:
            state = "stopped"
        elif conflict or (stop_session is not None and (not matched_stop or count < 2)):
            state = "uncertain"
        elif count < 2:
            state = "changed"
        else:
            state = "exception" if exception else "pattern"
        if not changes or state != changes[-1]["state"]:
            changes.append({"sequence": event["sequence"], "state": state})
    return {"state": state, "conversations": max(count, 1),
            **({"evolution": changes} if len(changes) > 1 else {}),
            **({"resumed": True} if stop_session is not None and state == "pattern" else {})}


def _history(reports):
    """One vote per conversation. Keep exceptions in the evidence, out of routine support."""
    ordered = sorted(reports, key=lambda item: item[0]["sequence"])
    regular = [(event, fields, value) for event, fields, value in ordered if fields["mode"] != "exception"]
    if len({event["scope"]["conversation_id"] for event, _, _ in regular}) < 2:
        return None
    # In "I recorded X with Y" the object alone cannot distinguish recording from editing.
    # Apply the same constraint to host interpretations and literal reports.
    actions = set()
    for event, fields, _ in regular:
        if fields["mode"] == "use":
            action = event["observed"]["content"]["text"][slice(*fields["action"])].casefold()
            actions.add("use" if action in ("use", "used", "使用", "用") else action)
    if len(actions) > 1:
        return None
    return {**_evolution(ordered),
            "sources": [{**{k: event[k] for k in ("event_id", "revision", "sequence")},
                         **{k: fields[k] for k in ("mode", *FIELDS)},
                         **({"automatic": True} if fields.get("automatic") else {})} for event, fields, _ in ordered]}


def _mentions(conn, params, brain, events):
    """A missing annotation can veto a hint, never supply evidence or additional context."""
    mentions = defaultdict(dict)
    for event_id, event in events.items():
        text = event["observed"]["content"].get("text") or ""
        if len(text) > 20_000:  # Even the largest item budget cannot show the complete page.
            return None
        mentions[_scope(event)][event_id] = text.casefold()
    # Also catch a recent counterexample that missed retrieval altogether. The unique
    # brain sequence index bounds the range even when every row is unrelated or hidden.
    after = max(brain["durable_sequence"] - RECENT_EVENTS, min(e["sequence"] for e in events.values()))
    rows = conn.execute(
        "SELECT id,branch_id,document #>> '{observed,actor_ref}' AS actor,"
        "document #>> '{observed,workspace_ref}' AS project,"
        "left(document #>> '{observed,content,text}',%s) AS content FROM memory_events "
        "WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND sequence>%s AND sequence<=%s "
        "AND is_current AND NOT deleted AND NOT suppressed AND NOT retired AND document IS NOT NULL "
        "AND NOT (id=ANY(%s::text[])) AND document->>'origin'='user_statement' "
        "AND document #>> '{scope,visibility}'='private' AND document #>> '{observed,actor_role}'='user' "
        "AND document #>> '{observed,event_kind}'='message' AND document #>> '{observed,delivery_state}'='received' "
        "AND document->'utterance_segments' @> '[{\"act\":\"direct_statement\"}]'::jsonb",
        (MAX_REPORT, *params, after, brain["durable_sequence"], sorted(events)))
    for row in rows:
        scope = row["actor"], row["project"], row["branch_id"]
        if scope in mentions and row["content"]:
            mentions[scope][row["id"]] = row["content"].casefold()
    return mentions


def groups_for_read(service, conn, principal, brain, rows, note_overrides, *, singletons=False, allow_one=False):
    """Compare only whole indexed groups visible in this exact source selection."""
    params = service._params(principal, brain["id"])
    events = {row["document"]["event_id"]: row["document"] for row in rows
              if row["document"]["observed"]["actor_role"] == "user"}
    if len(events) < (1 if singletons or allow_one else 2):
        return {}, False
    indexed = conn.execute(
        "SELECT event_id,event_revision,experience FROM memory_message_cues "
        "WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND experience IS NOT NULL "
        "AND event_id=ANY(%s::text[])", (*params, sorted(events))).fetchall()
    if len(indexed) < (1 if singletons or allow_one else 2):
        return {}, False
    groups = defaultdict(list)
    for row in indexed:
        groups[row["experience"]["group"]].append(row)
    from .experience_comparisons import MAX_PURPOSES

    compare = not singletons and 2 <= len(groups) <= MAX_PURPOSES and service.embedding_provider is not None
    candidates = [key for key, group in groups.items()
                  if singletons or compare or len(group) > 1 or group[0]["experience"].get("review_pair")]
    if not candidates:
        return {}, False
    # A partial group could omit a stop or switch. One indexed lookup per purpose
    # suffices, even if a popular purpose has thousands of older reports.
    missing = {row["key"] for row in conn.execute(
        "SELECT key FROM unnest(%s::text[]) AS g(key) WHERE EXISTS ("
        "SELECT 1 FROM memory_message_cues c WHERE c.tenant_id=%s AND c.owner_id=%s AND c.brain_id=%s "
        "AND c.experience IS NOT NULL AND c.experience->>'group'=g.key AND NOT (c.event_id=ANY(%s::text[])))",
        (candidates, *params, sorted(events)))}
    blocked = overruled_messages(service, conn, principal, brain, events, note_overrides=note_overrides)
    blocked.update(_protected(conn, params, events))
    boundaries = _boundary_view(_state(service, conn, principal, brain["id"]))
    mentions = _mentions(conn, params, brain, events)
    if mentions is None:
        return {}, False
    result = {}
    for key in candidates:
        ids = {r["event_id"] for r in groups[key]}
        if key in missing or ids & blocked:
            continue
        reports = []
        for row in groups[key]:
            event, fields = events[row["event_id"]], row["experience"]
            # Preserve old inferred offsets on disk. They cannot count as host-reviewed evidence.
            if row["event_revision"] != event["revision"] or fields["version"] != VERSION:
                break
            text = event["observed"]["content"]["text"]
            quotes = {name: text[slice(*fields[name])] for name in FIELDS}
            spans = _evidence(event, boundaries, {**quotes, "mode": fields["mode"]})
            if fields.get("automatic") and report(text) != {**quotes, "mode": fields["mode"]}:
                break
            if _key(event, quotes["purpose"]) != key or spans != {k: fields[k] for k in FIELDS}:
                break
            reports.append((event, fields, quotes["value"]))
        else:
            purpose = quotes["purpose"].casefold()
            if any(purpose in content for event_id, content in mentions[_scope(event)].items()
                   if event_id not in ids):
                continue
            result[key] = _scope(event), purpose, reports
    return result, compare and len(result) == len(groups)


def partner_for_read(service, conn, principal, brain, groups, selected):
    """Complete at most one reviewed transition. A lone hit never authorizes an unverified neighbor."""
    singles = [entries[0] for _, _, entries in groups.values() if len(entries) == 1]
    pairs = Counter(fields.get("review_pair") for _, fields, _ in singles)
    pending = [item for item in singles if (key := item[1].get("review_pair")) and pairs[key] == 1]
    if not pending:
        return None
    direct = max(pending, key=lambda item: item[0]["sequence"])
    event, fields, _ = direct
    pair = fields["review_pair"]
    params = service._params(principal, brain["id"])
    rows = conn.execute(
        "SELECT e.document FROM memory_message_cues c JOIN memory_events e "
        "ON (e.tenant_id,e.owner_id,e.brain_id,e.id,e.revision)="
        "(c.tenant_id,c.owner_id,c.brain_id,c.event_id,c.event_revision) "
        "WHERE c.tenant_id=%s AND c.owner_id=%s AND c.brain_id=%s "
        "AND c.experience->>'review_pair'=%s AND c.event_id<>%s "
        "AND e.is_current AND NOT e.deleted AND NOT e.suppressed AND NOT e.retired "
        "AND e.document IS NOT NULL LIMIT 2", (*params, pair, event["event_id"])).fetchall()
    if len(rows) != 1:
        return None
    # Repeat all ordinary read checks, including conflicting mentions in the selected page,
    # sensitive notes, note and span corrections, and independent verification of both roles.
    other = rows[0]["document"]
    if (_scope(event) != _scope(other) or event["scope"]["conversation_id"] == other["scope"]["conversation_id"]):
        return None
    verified, _ = groups_for_read(service, conn, principal, brain, [*selected, *rows], None, singletons=True)
    if fields["group"] not in verified:
        return None
    for _, _, reports in verified.values():
        if not any(e["event_id"] == other["event_id"] for e, _, _ in reports):
            continue
        ordered = sorted([direct, *reports], key=lambda item: item[0]["sequence"])
        if (len(ordered) != 2 or any(f.get("automatic") or f.get("review_pair") != pair for _, f, _ in ordered)
                or digest([[e["event_id"], e["revision"]] for e, _, _ in ordered]) != pair):
            continue
        history = _history(ordered)
        if not history or history["state"] not in ("changed", "stopped"):
            continue
        observed = other["observed"]
        original = {key: other[key] for key in ("event_id", "revision", "sequence")}
        original.update(text=observed["content"]["text"], actor_role="user",
                        conversation_id=other["scope"]["conversation_id"], recorded_at=other["system_time"]["recorded_at"])
        if observed.get("workspace_ref"):
            original["workspaces"] = [observed["workspace_ref"]]
        return {"original": original, "comparison": {"possible_state": history["state"],
                                                     "sources": history["sources"], "reviewed_by_host": True}}
    return None


def describe(snapshot, provider):
    """Run the optional local comparison outside the brain lock on the same complete response."""
    from .experience_comparisons import pairs

    groups, compare = snapshot
    result = {}
    histories = [history for _, _, reports in groups.values() if (history := _history(reports))]
    if histories:
        result["experience_histories"] = sorted(histories, key=lambda h: h["sources"][-1]["sequence"], reverse=True)
    reviewed = defaultdict(list)
    for key, (_, _, reports) in groups.items():
        if len(reports) == 1 and (pair := reports[0][1].get("review_pair")):
            reviewed[pair].append(key)
    comparisons = []
    links = [(*members, True) for members in reviewed.values() if len(members) == 2]
    if compare:
        unpaired = {key: group for key, group in groups.items()
                    if not any(fields.get("review_pair") for _, fields, _ in group[2])}
        if len(unpaired) >= 2:
            links.extend((a, b, False) for a, b in pairs(provider, unpaired))
    for a, b, by_host in links:
        if groups[a][0] != groups[b][0]:
            continue
        if history := _history(groups[a][2] + groups[b][2]):
            comparisons.append({"possible_state": history["state"], "sources": history["sources"],
                                **({"reviewed_by_host": True} if by_host else {}),
                                **{k: history[k] for k in ("evolution", "resumed") if k in history}})
    if comparisons:
        result["experience_comparisons"] = sorted(
            comparisons, key=lambda h: h["sources"][-1]["sequence"], reverse=True)
    return result
