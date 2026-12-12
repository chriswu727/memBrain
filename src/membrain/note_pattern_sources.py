"""Verify the current private sources of recurring notes in the service's read transaction."""
from collections import defaultdict

from .choice_changes import link_changes
from .choice_evolution import Choices, Witness
from .choices import choice
from .note_patterns import KINDS, _sentence, _topic

MAX_SOURCES = 128


def statement_sources(service, conn, principal, brain, rows, lineage, *, full_page):
    """Read a bounded batch of original statements in the same transaction as the notes.

    Never infer support from the number of note dependencies. They can include context, an
    assistant reply, pending references or an entire chain of superseded notes.
    """
    from . import cognition
    from .host import is_command
    from .note_lineage import overruled_messages
    from .note_sources import reference
    from .notes import NOTES_CONVERSATION, parse_note
    from .privacy import CONTACT_MARK, NUMBER_MARK, PRIVATE_MARK, SECRET_MARK, scrub
    from .relationship import _boundary_view, _state, kept_out

    groups = defaultdict(list)
    choices = Choices()
    for row in rows:
        note = row["document"]
        observed = note["observed"]
        refs = observed.get("source_references", [])
        ids = row["source_event_ids"]
        fields, sentence = parse_note(observed["content"].get("text", ""))
        places = row["source_workspaces"]
        eligible = (ids and len(ids) == len(refs) and note["event_id"] not in lineage
                    and row["conversation_id"] == NOTES_CONVERSATION and observed["actor_role"] == "assistant"
                    and not row["producer_ref"].startswith("membrain-import:") and len(places) <= 1
                    and fields.get("kind") in KINDS and not fields.get("sensitive"))
        if full_page:
            choices.add(fields, sentence, places, note["event_id"], ids, refs, eligible)
        if eligible:
            groups[_topic(fields, places), _sentence(sentence)].append((note["event_id"], ids, refs))

    needed = set()
    for entries in groups.values():
        ids = {key for _, sources, _ in entries for key in sources}
        if len(ids) > 1 and len(needed | ids) <= MAX_SOURCES:
            needed.update(ids)
    candidates = list(choices.candidates(needed, MAX_SOURCES))
    changes = list(choices.changes(needed, MAX_SOURCES))
    if not needed:
        return {}, {}
    excluded = overruled_messages(service, conn, principal, brain, needed)
    events = service._events(conn, principal, brain, event_ids=sorted(needed - excluded), limit=MAX_SOURCES)
    boundaries = _boundary_view(_state(service, conn, principal, brain["id"]))
    valid, reports = {}, {}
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
        if not segments or any(seg["act"] != "direct_statement" or "span" not in seg for seg in segments):
            continue
        project = observed.get("workspace_ref")
        original = ((candidates or changes) and observed["producer_ref"] != "archive-import"
                    and not observed["producer_ref"].startswith("membrain-import:") and scrub(text) == text)
        parsed = choice(text) if original and len(segments) == 1 else None
        witness = Witness(reference(observed), scope["conversation_id"], _sentence(text),
                          (project,) if project else (), event["sequence"], parsed)
        if len(segments) == 1:
            valid[event["event_id"]] = witness
        # Longer turns are context only. The note must match the entire source, never an excerpt.
        if original and changes and "\n" not in text and "\r" not in text:
            reports[event["event_id"]] = witness

    result = {}
    histories = choices.histories(candidates, valid)
    link_changes(changes, reports, histories)
    active = {ref["note_id"] for history in histories.values() if history["state"] == "pattern"
              for ref in history["sources"][history["earlier_count"]:]}
    for (_, sentence), entries in groups.items():
        # One witness per conversation, newest notes first. Only return IDs already on this page.
        witnesses = {}
        for note_id, sources, refs in entries:
            for key in sources:
                witness = valid.get(key)
                if witness and witness.reference in refs and sentence == witness.sentence:
                    witnesses.setdefault(witness.conversation, {"note_id": note_id, "event_id": key})
        if len(witnesses) > 1:
            evidence = list(witnesses.values())
            # Never give a legacy recurrence hint to a superseded or unresolved choice.
            if not choice(sentence) or all(ref["note_id"] in active for ref in evidence):
                result[evidence[0]["note_id"]] = evidence
    return result, histories
