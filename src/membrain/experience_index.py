"""Disposable, source-bound host interpretations of reports about the user's own choices.

The host supplies semantics. A literal span proves that the words occur in the message,
not that the host assigned them the right role. Never promote these hints into facts.
"""
from collections import defaultdict

from . import cognition
from .choices import choice
from .helpers import digest
from .note_lineage import overruled_messages
from .privacy import CONTACT_MARK, NUMBER_MARK, PRIVATE_MARK, SECRET_MARK, scrub
from .relationship import _boundary_view, _state, kept_out

FIELDS = ("purpose", "action", "value")
MODES = ("use", "switch", "stop", "exception")
MAX_REPORT = 600  # The unabridged default host handout.
VERSION = 1
RECENT_EVENTS = 128


def review_token(brain):
    return {key: brain[key] for key in ("scope_generation", "recording_revision")}


def _evidence(event, boundaries, proposal):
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
            or text != " ".join(text.split()) or scrub(text) != text or is_command(text)
            or any(mark in text for mark in (CONTACT_MARK, NUMBER_MARK, PRIVATE_MARK, SECRET_MARK))
            or kept_out(text, boundaries) or cognition._world(observed, text) != "real_world"):
        return None
    spans = _spans(text, proposal)
    if not spans:
        return None
    parts = cognition.evidence_segments(event)
    if not all(part["act"] == "direct_statement" and "span" in part for part in parts):
        return None
    if not any(all(p["span"]["start"] <= left < right <= p["span"]["end"] for left, right in spans.values())
               for p in parts):
        return None
    # If the literal reader already recognizes the report, do not let an annotation
    # turn a preference into actual use, reverse a stop or select the old choice.
    literal = choice(text)
    if literal and (literal.preference or literal.mode != proposal["mode"] or literal.value != proposal["value"]):
        return None
    return spans


def _spans(text, proposal):
    """Unicode code point offsets in the original. Neither guess nor take a partial token."""
    spans = {}
    for name in FIELDS:
        quote = proposal.get(name)
        if not isinstance(quote, str) or not 1 <= len(quote) <= 60 or quote != quote.strip():
            return None
        start = text.find(quote)
        stop = start + len(quote)
        if start < 0 or text.find(quote, start + 1) >= 0 or not any(c.isalnum() for c in quote):
            return None
        if any(start < right and stop > left for left, right in spans.values()):
            return None
        for pos in (start, stop):
            if 0 < pos < len(text) and all(c.isascii() and c.isalnum() for c in text[pos - 1:pos + 1]):
                return None
        spans[name] = [start, stop]
    return spans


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


def prepare(service, conn, principal, brain, by_sequence, keys, previous):
    """Called inside the cue write lock, after vector calculation and correction checks."""
    if not keys:
        return {}
    params = service._params(principal, brain["id"])
    keys = keys - _protected(conn, params, keys)
    boundaries = _boundary_view(_state(service, conn, principal, brain["id"]))
    result = {}
    for event in service._events(conn, principal, brain, event_ids=sorted(keys), limit=len(keys)):
        proposal = by_sequence.get(event["sequence"])
        if not proposal or event["sequence"] <= previous:
            continue
        if proposal.get("mode") not in MODES or any(
                type(proposal.get(k)) is not int or proposal[k] != v for k, v in review_token(brain).items()):
            continue
        spans = _evidence(event, boundaries, proposal)
        if spans:
            result[event["event_id"]] = {
                "version": VERSION, "mode": proposal["mode"], "group": _key(event, proposal["purpose"]), **spans}
    return result


def _history(reports):
    """One vote per conversation. Keep exceptions in the evidence, out of routine support."""
    ordered = sorted(reports, key=lambda item: item[0]["sequence"])
    regular = [(event, fields, value) for event, fields, value in ordered if fields["mode"] != "exception"]
    if len({event["scope"]["conversation_id"] for event, _, _ in regular}) < 2:
        return None
    start = max((i for i, (_, f, _) in enumerate(regular) if f["mode"] in ("switch", "stop")), default=0)
    period = regular[start:]
    count = len({event["scope"]["conversation_id"] for event, _, _ in period})
    _, first, value = period[0]
    if first["mode"] == "stop":
        prior_match = start and regular[start - 1][2] == value
        state = "stopped" if len(period) == 1 and prior_match else "uncertain"
    elif any(v != value for _, _, v in period):
        state = "uncertain"
    elif count < 2:
        state = "changed"
    elif any(f["mode"] == "exception" and e["sequence"] > period[0][0]["sequence"] for e, f, _ in ordered):
        state = "exception"
    else:
        state = "pattern"
    return {"state": state, "conversations": count,
            "sources": [{**{k: event[k] for k in ("event_id", "revision", "sequence")},
                         **{k: fields[k] for k in ("mode", *FIELDS)}} for event, fields, _ in ordered]}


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


def histories(service, conn, principal, brain, rows, note_overrides):
    """Compare only whole indexed groups visible in this exact source selection."""
    params = service._params(principal, brain["id"])
    events = {row["document"]["event_id"]: row["document"] for row in rows
              if row["document"]["observed"]["actor_role"] == "user"}
    if len(events) < 2:
        return []
    indexed = conn.execute(
        "SELECT event_id,event_revision,experience FROM memory_message_cues "
        "WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND experience IS NOT NULL "
        "AND event_id=ANY(%s::text[])", (*params, sorted(events))).fetchall()
    if len(indexed) < 2:
        return []
    groups = defaultdict(list)
    for row in indexed:
        groups[row["experience"]["group"]].append(row)
    candidates = [key for key in groups if len(groups[key]) > 1]
    if not candidates:
        return []
    # One invisible alternative can reverse a pattern. A single extra row suffices to veto.
    present = defaultdict(set)
    for row in conn.execute(
            "SELECT experience->>'group' AS key,event_id FROM memory_message_cues "
            "WHERE tenant_id=%s AND owner_id=%s AND brain_id=%s AND experience IS NOT NULL "
            "AND experience->>'group'=ANY(%s::text[]) LIMIT %s", (*params, candidates, len(events) + 1)):
        present[row["key"]].add(row["event_id"])
    if sum(map(len, present.values())) > len(events):
        return []
    blocked = overruled_messages(service, conn, principal, brain, events, note_overrides=note_overrides)
    blocked.update(_protected(conn, params, events))
    boundaries = _boundary_view(_state(service, conn, principal, brain["id"]))
    mentions = _mentions(conn, params, brain, events)
    if mentions is None:
        return []
    result = []
    for key in candidates:
        if present[key] != {r["event_id"] for r in groups[key]} or present[key] & blocked:
            continue
        reports = []
        for row in groups[key]:
            event, fields = events[row["event_id"]], row["experience"]
            if row["event_revision"] != event["revision"] or fields["version"] != VERSION:
                break
            text = event["observed"]["content"]["text"]
            quotes = {name: text[slice(*fields[name])] for name in FIELDS}
            spans = _evidence(event, boundaries, {**quotes, "mode": fields["mode"]})
            if _key(event, quotes["purpose"]) != key or spans != {k: fields[k] for k in FIELDS}:
                break
            reports.append((event, fields, quotes["value"]))
        else:
            purpose = quotes["purpose"].casefold()
            if any(purpose in content for event_id, content in mentions[_scope(event)].items()
                   if event_id not in present[key]):
                continue
            if history := _history(reports):
                result.append(history)
    return sorted(result, key=lambda item: item["sources"][-1]["sequence"], reverse=True)
