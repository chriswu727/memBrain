"""Disposable interpretations of the user's own choices, from literal reports or the host.

Literal spans verify the words, not their interpretation. Never promote these hints into facts.
"""
from collections import defaultdict

from . import activity_semantics, cognition
from .choices import attributed_request, choice, report, report_spans, review_candidate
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
            if any(not bounds[k][0] <= left < right <= bounds[k][1] for k, (left, right) in spans.items()):
                return None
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
    """The initial read and locked write apply the same eligibility and source checks."""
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


def inference_inputs(service, conn, principal, brain, proposals, found):
    """Snapshot only authorized cue-only sources. Never send raw text to an arbitrary embedding provider."""
    requests = {n: p for n, p in proposals.items() if p.get("semantic") is True and "source" in p}
    if not requests or not activity_semantics.enabled(service.embedding_provider):
        return {}
    params = service._params(principal, brain["id"])
    cursor = conn.execute("SELECT reviewed_through_sequence FROM memory_cue_progress "
                          "WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s", params).fetchone()
    previous = cursor["reviewed_through_sequence"] if cursor else 0
    keys = {key for key, (_, cue) in found.items() if cue}
    keys -= overruled_messages(service, conn, principal, brain, keys)
    inputs = {}
    for event, _, boundaries in _reviewable(service, conn, principal, brain, requests, keys, previous):
        text = eligible_text(event)
        if (not text or kept_out(text, boundaries) or report(text)
                or any(part["act"] != "direct_statement" for part in cognition.evidence_segments(event))):
            continue
        inputs[event["event_id"]] = (event["revision"], text)
        if len(inputs) >= activity_semantics.MAX_REPORTS:
            break
    return inputs


def prepare(service, conn, principal, brain, by_sequence, keys, previous, inferred):
    """Recheck original event, revision and policy under the write lock after all inference."""
    result = {}
    for event, proposal, boundaries in _reviewable(service, conn, principal, brain, by_sequence, keys, previous):
        automatic = "source" in proposal and "confirmation" not in proposal
        version = VERSION
        if automatic:
            text = event["observed"]["content"].get("text")
            literal = report(text)
            prediction = inferred.get(event["event_id"])
            if (not literal and proposal.get("semantic") is True and prediction
                    and activity_semantics.enabled(service.embedding_provider)
                    and prediction[:2] == (event["revision"], text)):
                version = activity_semantics.VERSION
                proposal = prediction[2]
            else:
                proposal = literal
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
            result[event["event_id"]] = {
                "version": version, "mode": proposal["mode"], "group": _key(event, proposal["purpose"]), **spans,
                **({"automatic": True} if automatic else {})}
    return result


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
    # A semantic span can include incidental context or drop a qualifier.
    # Neither equate nested names nor infer a conflict from that difference.
    values = {value.casefold() for _, _, value in regular}
    for _, fields, value in regular:
        if fields["version"] in activity_semantics.VERSIONS:
            term = value.casefold()
            if any(term != other and (term in other or other in term) for other in values):
                return None
    return {**_evolution(ordered),
            "sources": [{**{k: event[k] for k in ("event_id", "revision", "sequence")},
                         **{k: fields[k] for k in ("mode", *FIELDS)},
                         **({"automatic": True} if fields.get("automatic") else {}),
                         **({"semantic": True, "reader_version": fields["version"]}
                            if fields["version"] in activity_semantics.VERSIONS else {})}
                        for event, fields, _ in ordered]}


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


def groups_for_read(service, conn, principal, brain, rows, note_overrides):
    """Compare only whole indexed groups visible in this exact source selection."""
    params = service._params(principal, brain["id"])
    events = {row["document"]["event_id"]: row["document"] for row in rows
              if row["document"]["observed"]["actor_role"] == "user"}
    if len(events) < 2:
        return {}, False
    indexed = conn.execute(
        "SELECT event_id,event_revision,experience FROM memory_message_cues "
        "WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND experience IS NOT NULL "
        "AND event_id=ANY(%s::text[])", (*params, sorted(events))).fetchall()
    if len(indexed) < 2:
        return {}, False
    groups = defaultdict(list)
    for row in indexed:
        groups[row["experience"]["group"]].append(row)
    from .experience_comparisons import MAX_PURPOSES

    compare = 2 <= len(groups) <= MAX_PURPOSES and service.embedding_provider is not None
    candidates = [key for key in groups if compare or len(groups[key]) > 1]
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
            inferred = fields["version"] in activity_semantics.VERSIONS
            if (row["event_revision"] != event["revision"]
                    or (inferred and not (fields.get("automatic") and activity_semantics.enabled(service.embedding_provider)))
                    or (not inferred and fields["version"] != VERSION)):
                break
            text = event["observed"]["content"]["text"]
            quotes = {name: text[slice(*fields[name])] for name in FIELDS}
            spans = _evidence(event, boundaries, {**quotes, "mode": fields["mode"]})
            if fields.get("automatic") and not inferred and report(text) != {**quotes, "mode": fields["mode"]}:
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


def describe(snapshot, provider):
    """Run the optional local comparison outside the brain lock on the same complete response."""
    from .experience_comparisons import pairs

    groups, compare = snapshot
    result = {}
    histories = [history for _, _, reports in groups.values() if (history := _history(reports))]
    if histories:
        result["experience_histories"] = sorted(histories, key=lambda h: h["sources"][-1]["sequence"], reverse=True)
    if compare:
        comparisons = []
        for a, b in pairs(provider, groups):
            if history := _history(groups[a][2] + groups[b][2]):
                comparisons.append({"possible_state": history["state"], "sources": history["sources"],
                                    **{k: history[k] for k in ("evolution", "resumed") if k in history}})
        if comparisons:
            result["experience_comparisons"] = sorted(
                comparisons, key=lambda h: h["sources"][-1]["sequence"], reverse=True)
    return result
