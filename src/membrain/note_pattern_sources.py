"""Verify the current private sources of recurring notes in the service's read transaction."""
from collections import defaultdict

from .note_patterns import KINDS, _sentence, _topic

MAX_SOURCES = 128


def statement_sources(service, conn, principal, brain, rows, lineage):
    """Read a bounded batch of original statements in the same transaction as the notes.

    Never infer support from the number of note dependencies. They can include context, an
    assistant reply, pending references or an entire chain of superseded notes.
    """
    from . import cognition
    from .host import is_command
    from .note_lineage import overruled_messages
    from .note_sources import reference
    from .notes import NOTES_CONVERSATION, parse_note
    from .privacy import CONTACT_MARK, NUMBER_MARK, PRIVATE_MARK, SECRET_MARK
    from .relationship import _boundary_view, _state, kept_out

    groups = defaultdict(list)
    for row in rows:
        note = row["document"]
        observed = note["observed"]
        refs = observed.get("source_references", [])
        ids = row["source_event_ids"]
        if (not ids or len(ids) != len(refs) or note["event_id"] in lineage
                or row["conversation_id"] != NOTES_CONVERSATION or observed["actor_role"] != "assistant"
                or row["producer_ref"].startswith("membrain-import:") or len(row["source_workspaces"]) > 1):
            continue
        fields, sentence = parse_note(observed["content"].get("text", ""))
        if fields.get("kind") not in KINDS or fields.get("sensitive"):
            continue
        groups[_topic(fields, row["source_workspaces"]), _sentence(sentence)].append((note["event_id"], ids, refs))

    needed = set()
    for entries in groups.values():
        ids = {key for _, sources, _ in entries for key in sources}
        if len(ids) > 1 and len(needed | ids) <= MAX_SOURCES:
            needed.update(ids)
    if not needed:
        return {}
    excluded = overruled_messages(service, conn, principal, brain, needed)
    events = service._events(conn, principal, brain, event_ids=sorted(needed - excluded), limit=MAX_SOURCES)
    boundaries = _boundary_view(_state(service, conn, principal, brain["id"]))
    valid = {}
    for event in events:
        observed = event["observed"]
        scope = event["scope"]
        text = observed["content"].get("text", "")
        if (not text or len(text) > 1024 or observed["actor_role"] != "user"
                or observed["event_kind"] != "message" or observed["delivery_state"] != "received"
                or observed["content"]["media_type"] != "text/plain" or observed.get("parent_source_event_keys")
                or observed.get("source_references") or not scope.get("conversation_id")
                or scope["visibility"] != "private" or scope["conversation_id"] == NOTES_CONVERSATION
                or any(mark in text for mark in (CONTACT_MARK, NUMBER_MARK, PRIVATE_MARK, SECRET_MARK))
                or is_command(text) or kept_out(text, boundaries) or cognition._world(observed, text) != "real_world"):
            continue
        # An isolated sentence from a longer turn may omit a qualification or a retraction.
        segments = cognition.evidence_segments(event)
        if len(segments) == 1 and segments[0]["act"] == "direct_statement" and "span" in segments[0]:
            valid[event["event_id"]] = (reference(observed), scope["conversation_id"], _sentence(text))

    result = {}
    for (_, sentence), entries in groups.items():
        # One witness per conversation, newest notes first. Only return IDs already on this page.
        witnesses = {}
        for note_id, sources, refs in entries:
            for key in sources:
                if key in valid:
                    ref, conversation, statement = valid[key]
                    if ref in refs and sentence == statement:
                        witnesses.setdefault(conversation, {"note_id": note_id, "event_id": key})
        if len(witnesses) > 1:
            evidence = list(witnesses.values())
            result[evidence[0]["note_id"]] = evidence
    return result
