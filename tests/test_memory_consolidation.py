"""The host's own AI indexes earlier messages: memBrain hands it a batch and saves the cues it returns.

memBrain calls no model for this. Once a handful of messages await indexing, a new session is told so in one
sentence; the consolidation tool hands the AI a batch with instructions; its second call saves the cues, and the
batch counts as read. Afterwards recall reaches a message through its cue and the sentence is gone.
"""
import asyncio

import pytest

from membrain import desktop, embedded_database, host
from membrain.mcp_server import create_server

pytestmark = pytest.mark.skipif(not embedded_database.available(),
                                reason="embedded PostgreSQL binaries are not installed")

POTTERY = "I signed up for a pottery class on Thursdays."
THANKS = "Thanks, that helps a lot!"


@pytest.fixture(autouse=True)
def no_model_download(monkeypatch):
    monkeypatch.setenv("MEMBRAIN_SEMANTIC", "0")


def _turn(directory, session, text, reply, turn_id):
    host.prompt_context(directory, session, text, turn_id=turn_id, include_source=True)
    host.finish_turn(directory, session, reply, turn_id=turn_id)


def _call(server, name, arguments):
    _, result = asyncio.run(server.call_tool(name, arguments))
    return result


def test_the_host_ai_is_asked_once_to_index_earlier_messages_and_recall_then_finds_them(tmp_path):
    directory = tmp_path / "brain"
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            server = create_server(client, directory=directory)
            assert "not been indexed" not in host.session_context(directory, "first")  # Nothing stored yet.
            assert "error" in _call(server, "memory_consolidate", {"cues": []})  # No batch was handed out.
            _turn(directory, "monday", POTTERY, "That sounds fun.", "1")
            _turn(directory, "monday", THANKS, "Any time.", "2")
            # Two messages are not worth the host's model calls: it is asked once a handful have gathered.
            assert "not been indexed" not in host.session_context(directory, "monday-evening")
            for number, text in enumerate(("My sister Ana moved to Porto.", "What is 3 cups in millilitres?",
                                           "I am vegetarian."), start=3):
                _turn(directory, "monday", text, "Noted.", str(number))

            opening = host.session_context(directory, "tuesday")
            assert "5 earlier messages have not been indexed by memory yet." in opening
            assert "memory_consolidate" in opening and "then write your reply." in opening
            assert "not been indexed" not in host.session_context(directory, "tuesday", tools=None)

            batch = _call(server, "memory_consolidate", {})
            assert [message["text"] for message in batch["messages"]][:2] == [POTTERY, THANKS]
            assert len(batch["messages"]) == 5 and batch["remaining"] == 5
            assert all(type(message["id"]) is int and len(message["date"]) == 10 for message in batch["messages"])
            assert "WHAT KIND of fact" in batch["instructions"] and "reviewed_through" not in batch

            # What a host AI sends back: cues for the facts, none for the thanks and the question. It does not
            # have to repeat which batch it is answering.
            first, sister = batch["messages"][0]["id"], batch["messages"][2]["id"]
            for wrong in ({"cues": [{"id": "one", "cues": ["x"]}]}, {"cues": [{"id": 10_000, "cues": ["x"]}]},
                          {"cues": [{"id": first}]}):
                assert "error" in _call(server, "memory_consolidate", wrong)
            saved = _call(server, "memory_consolidate", {"cues": [
                {"id": first, "cues": ["user hobbies and activities"]},
                {"id": sister, "cues": ["user's sister where she lives", "user family members"]}]})
            assert (saved["indexed"], saved["skipped"], saved["remaining"]) == (2, 0, 0)
            assert "few words" in saved["note"]
            assert "If you already wrote it before calling this tool, do not write it again" in saved["note"]
            assert "call no other tool" in saved["note"]
            assert _call(server, "memory_consolidate", {})["messages"] == []
            assert "not been indexed" not in host.session_context(directory, "wednesday")

            found = _call(server, "memory_recall", {"query": "What are my hobbies?", "with_ids": True})
            assert any(record["text"] == POTTERY for record in found["records"])
            assert "hobbies and activities" not in str(found)

            host.pause(directory)
            assert "paused" in _call(server, "memory_consolidate", {})["error"]
    finally:
        try:
            desktop.stop(directory)
        except desktop.DesktopError:
            pass


def test_messages_about_a_topic_the_user_asked_not_to_have_raised_are_never_handed_out(tmp_path):
    directory = tmp_path / "brain"
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            server = create_server(client, directory=directory)
            _turn(directory, "monday", "My ex Jordan called again last night and it rattled me.", "I'm sorry.", "1")
            _turn(directory, "monday", POTTERY, "That sounds fun.", "2")
            _turn(directory, "monday", "Jordan still has my bike, by the way.", "Noted.", "3")
            for number, text in enumerate(("My sister Ana moved to Porto.", "I am vegetarian.", THANKS), start=4):
                _turn(directory, "monday", text, "Noted.", str(number))
            _call(server, "memory_boundary", {"topic": "my ex", "aliases": ["Jordan"]})

            batch = _call(server, "memory_consolidate", {})
            shown = [message["text"] for message in batch["messages"]]
            assert shown == [POTTERY, "My sister Ana moved to Porto.", "I am vegetarian.", THANKS]
            assert "Jordan" not in str(batch) and "My ex" not in str(batch)

            # An id the batch did not hand out is refused, even though it lies before the batch's end.
            hidden = client.pending_message_cues(limit=1)["items"][0]["sequence"]
            assert "error" in _call(server, "memory_consolidate", {"cues": [{"id": hidden, "cues": ["user's ex"]}]})
            saved = _call(server, "memory_consolidate", {"cues": [
                {"id": batch["messages"][0]["id"], "cues": ["user hobbies and activities"]}]})
            # The two messages about the boundary topic count as read with the batch and carry no cue.
            assert (saved["indexed"], saved["remaining"]) == (1, 0)
            assert _call(server, "memory_consolidate", {})["messages"] == []

            # A batch that is wholly about the boundary topic is passed over, not shown.
            for number in range(7, 13):
                _turn(directory, "tuesday", f"Jordan texted me {number} times today.", "Noted.", str(number))
            assert _call(server, "memory_consolidate", {})["messages"] == []
            assert client.pending_message_cues(limit=1)["remaining"] == 0
    finally:
        try:
            desktop.stop(directory)
        except desktop.DesktopError:
            pass


def test_choice_history_survives_host_restart_and_reaches_session_and_search(tmp_path):
    from resume_correction_world import _source

    directory = tmp_path / "brain"
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            server = create_server(client, directory=directory)
            ids = []
            for day, text in (("one", "I used Ink for journaling."), ("two", "I chose Ink for journaling."),
                              ("three", "I switched to Slate for journaling.")):
                context = host.prompt_context(directory, day, text, turn_id="turn", include_source=True)
                sources, capture = _source(context)
                note = _call(server, "memory_note", {"text": text, "kind": "routine",
                             "source_messages": sources, "recording_capture": capture})
                ids.append(note["note_id"])
                host.finish_turn(directory, day, "Thanks.", turn_id="turn")
                if day == "two":
                    assert "same choice in 2 conversations" in host.session_context(directory, "interim")
        desktop.stop(directory)
        host.start(directory)
        opening = host.session_context(directory, "four")
        assert "user explicitly switched" in opening and "possible pattern" not in opening
        assert all(key in opening for key in ids)
        with host.ready_client(directory) as client:
            server = create_server(client, directory=directory)
            recall = _call(server, "memory_recall", {"query": "journaling"})
            assert "user explicitly switched" in str(recall)
            # The deletion picker still returns original records without inferred annotations.
            raw = _call(server, "memory_recall", {"query": "journaling", "with_ids": True})
            assert raw["records"] and "user explicitly switched" not in str(raw)
    finally:
        try:
            desktop.stop(directory)
        except desktop.DesktopError:
            pass


def test_two_pending_notes_gain_support_after_recording_and_lose_it_on_correction(tmp_path):
    from resume_correction_world import _source

    directory = tmp_path / "brain"
    coffee = "I usually drink coffee after dinner."
    corrected = "I no longer drink coffee after dinner."
    pattern = "user stated this in 2 conversations"
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            server = create_server(client, directory=directory)

            def tell(session, text, replaces=()):
                context = host.prompt_context(directory, session, text, turn_id="turn", include_source=True)
                sources, capture = _source(context)
                assert sources and capture
                result = _call(server, "memory_note", {"text": text, "kind": "routine", "replaces": list(replaces),
                                                       "source_messages": sources, "recording_capture": capture})
                assert result.get("note_id"), result
                host.finish_turn(directory, session, "Thanks.", turn_id="turn")
                return result["note_id"]

            first = tell("monday", coffee)
            assert pattern not in host.session_context(directory, "tuesday")
            second = tell("wednesday", coffee)
            start = host.session_context(directory, "thursday")
            assert pattern in start and first in start and second in start
            tell("friday", corrected, [first, second])
            after = host.session_context(directory, "saturday")
            assert pattern not in after and corrected in after
            batch = _call(server, "memory_consolidate", {})
            assert [item["text"] for item in batch["messages"]] == [corrected]
    finally:
        try:
            desktop.stop(directory)
        except desktop.DesktopError:
            pass


def test_consolidating_original_reports_shows_a_tentative_pattern_then_a_conflict(tmp_path):
    directory = tmp_path / "brain"
    first = "I used charcoal for figure drawing."
    second = "For figure drawing I used charcoal again."
    third = "I used chalk for figure drawing."
    proposal = {"purpose": "figure drawing", "action": "used", "value": "charcoal", "mode": "use"}

    def consolidate(server, *values):
        batch = _call(server, "memory_consolidate", {})
        assert "experience" in batch["instructions"] and "experience_review" not in batch
        entries = [{"id": msg["id"], "cues": ["art supplies"],
                    "experience": {**proposal, "value": value, "scope_generation": -1}}
                   for msg, value in zip(batch["messages"], values, strict=True)]
        return _call(server, "memory_consolidate", {"cues": entries})

    query = {"query": "figure drawing"}
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            server = create_server(client, directory=directory)
            for i, text in enumerate((first, second, "I signed up for a pottery class.")):
                _turn(directory, f"session-{i}", text, "Thanks.", str(i))
            saved = consolidate(server, "charcoal", "charcoal", "x" * 61)
            assert saved["indexed"] == 3 and saved["experiences_indexed"] == 2, saved
            context = _call(server, "memory_recall", query)["context"]
            assert first in context and second in context and "repeated use" in context, context
            assert "Current choice unconfirmed" in context and "[E1 · " in context and "[E2 · " in context
            raw = _call(server, "memory_recall", {**query, "with_ids": True})
            assert raw["records"] and "repeated use" not in str(raw)
            assert "repeated use" not in host.recall_context(client, query["query"], notes=True)
            limited = host.recall_context(client, query["query"], notes=True, deliberate=True, limit=len(context) - 1)
            assert len(limited) < len(context) and "repeated use" not in limited and "[E1 · " not in limited
        desktop.stop(directory)
        host.start(directory)
        with host.ready_client(directory) as client:
            server = create_server(client, directory=directory)
            assert "repeated use" in _call(server, "memory_recall", query)["context"]
            _turn(directory, "session-3", third, "Thanks.", "3")
            pending = _call(server, "memory_recall", query)["context"]
            assert third in pending and "repeated use" not in pending
            assert consolidate(server, "chalk")["experiences_indexed"] == 1
            context = _call(server, "memory_recall", query)["context"]
            assert third in context and "differing choices" in context and "repeated use" not in context, context
    finally:
        try:
            desktop.stop(directory)
        except desktop.DesktopError:
            pass


def test_the_stateful_host_can_trace_a_switch_with_only_category_cues(tmp_path):
    directory = tmp_path / "brain"
    first = "I used the blue notebook for field notes."
    second = "I switched to a tablet for field notes."
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            server = create_server(client, directory=directory)
            for i, statement in enumerate((first, second)):
                _turn(directory, f"field-trip-{i}", statement, "Thanks.", str(i))
            batch = _call(server, "memory_consolidate", {})
            assert "experience_source" not in str(batch)
            entries = [{"id": m["id"], "cues": ["user writing tools"]} for m in batch["messages"]]
            saved = _call(server, "memory_consolidate", {"cues": entries})
            assert saved["experiences_indexed"] == 2, saved
            query = {"query": "field notes"}
            context = _call(server, "memory_recall", query)["context"]
            assert first in context and second in context and "a switch" in context, context
            assert "Current choice unconfirmed" in context and "(switch)" in context
            assert "a switch" not in str(_call(server, "memory_recall", {**query, "with_ids": True}))
    finally:
        try:
            desktop.stop(directory)
        except desktop.DesktopError:
            pass
