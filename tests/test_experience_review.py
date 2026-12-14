"""A sentence in a longer message needs the reviewing host's explicit agreement."""
from contextlib import suppress

import pytest
from test_automatic_reports import Handout, automatic_batch
from test_experience_index import FIRST, SECOND, USE, args, batch, histories, observe, submit
from test_memory_consolidation import _call, _turn
from test_note_lineage import forget, write
from test_timeline import brain as brain

from membrain import desktop, embedded_database, host, message_cues
from membrain.helpers import digest
from membrain.mcp_server import create_server
from membrain.recording_control import set_recording

database = pytest.mark.integration
STORY = "We had a long day. " + FIRST


def test_the_tool_remembers_only_fingerprints_and_requires_an_intact_source_even_for_explicit_roles():
    client, session = Handout(), {}
    first, second = client.offer["items"]
    first.update(text=STORY, experience_candidate=USE)
    del second["experience_source"]
    offered = host.consolidate(client, handed_out=session)
    draft, abbreviated = offered["messages"]
    assert draft["activity"] == "review" and draft["candidate"] == USE
    assert "candidate" not in abbreviated and "activity" not in abbreviated
    assert not any(word in str(session) for word in (STORY, *USE.values()))
    assert host.consolidate(client)["messages"][0].keys() == {"date", "id", "text"}
    host.consolidate(client, [{"id": first["sequence"], "cues": ["art"], "experience": "confirm"},
                              {"id": second["sequence"], "cues": ["art"], "experience": USE}], handed_out=session)
    assert client.written[0]["experience"]["confirmation"] == digest([first["experience_source"], USE])
    assert "experience" not in client.written[1] and not session


@database
@pytest.mark.parametrize("text", [
    FIRST + " I switched to chalk for figure drawing.",
    "I stopped using charcoal for figure drawing. " + FIRST,
    "I used a stick of charcoal for figure drawing.",
    "It got dark. I prefer charcoal for figure drawing.",
])
def test_an_annotation_cannot_drop_a_conflict_or_move_words_between_roles(brain, text):
    brain.say(text)
    proposal = USE
    if "stick" in text:
        proposal = {**USE, "value": "stick", "purpose": "charcoal"}
    if "prefer" in text:
        proposal = {**USE, "action": "prefer"}
    assert submit(brain, *batch(brain, proposal))["experiences_indexed"] == 0


@database
def test_host_can_separate_the_activity_and_the_tool_from_their_surroundings(brain):
    ids = [brain.say("I used charcoal for figure drawing outdoors."),
           brain.say("For figure drawing, I used charcoal indoors.", conversation="second")]
    assert submit(brain, *batch(brain, USE, USE))["experiences_indexed"] == 2
    history, = histories(brain, ids)
    assert history["state"] == "pattern" and all("automatic" not in ref for ref in history["sources"])


@database
def test_a_specific_action_and_a_generic_one_cannot_vote_on_the_same_object_alone(brain):
    ids = [brain.say("I recorded interviews with Studio."),
           brain.say("I used Studio to edit interviews.", conversation="second")]
    common = {"mode": "use", "purpose": "interviews", "value": "Studio"}
    items = batch(brain, {**common, "action": "recorded"}, {**common, "action": "used"})
    assert submit(brain, *items)["experiences_indexed"] == 2
    assert not histories(brain, ids)


@database
def test_repeated_value_can_be_grounded_in_one_statement_but_never_borrowed(brain):
    story = "The charcoal was a gift. " + FIRST
    ids = [brain.say(story), brain.say(SECOND, conversation="next")]
    assert submit(brain, *batch(brain, USE, USE))["experiences_indexed"] == 2
    ref = histories(brain, ids)[0]["sources"][0]
    assert ref["value"][0] == story.rindex("charcoal")


@pytest.mark.skipif(not embedded_database.available(), reason="embedded PostgreSQL binaries are not installed")
def test_mcp_confirmation_supports_recall_but_other_cues_stay_independent(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMBRAIN_SEMANTIC", "0")
    directory = tmp_path / "brain"
    texts = [STORY, SECOND, "It was quiet. I used ink for portraits.",
             "I used chalk for drawing the hills visible from the garden.", "I used pencils for sketches."]
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            server = create_server(client, directory=directory)
            for i, text in enumerate(texts):
                _turn(directory, f"session-{i}", text, "Thanks.", str(i))
            batch = _call(server, "memory_consolidate", {})
            assert "experience_source" not in str(batch) and "experience_review" not in batch
            messages = batch["messages"]
            assert [m["text"] for m in messages] == texts
            assert [m.get("candidate") for m in messages] == [
                USE, None, {**USE, "purpose": "portraits", "value": "ink"},
                {**USE, "purpose": "drawing the hills visible from the garden", "value": "chalk"}, None]
            entries = [{"id": m["id"], "cues": ["art supplies"]} for m in messages]
            entries[0]["experience"] = "confirm"
            # A veto, an omitted response, and a confirmation without a candidate are cues only.
            entries[2]["experience"] = None
            entries[4]["experience"] = "confirm"
            saved = _call(server, "memory_consolidate", {"cues": entries})
            assert (saved["indexed"], saved["experiences_indexed"]) == (5, 2), saved
            ids = [row["event_id"] for row in client.timeline()["items"]]
            history, = client.timeline(event_ids=ids, experiences=True)["experience_histories"]
            reviewed, automatic = history["sources"]
            assert "automatic" not in reviewed and automatic["automatic"]
            for field in ("purpose", "action", "value"):
                assert STORY[slice(*reviewed[field])] == USE[field]
            context = _call(server, "memory_recall", {"query": "figure drawing"})["context"]
            assert "repeated use" in context and STORY in context and SECOND in context
    finally:
        with suppress(desktop.DesktopError):
            desktop.stop(directory)


@database
@pytest.mark.parametrize("change", ["source", "candidate", "pause_resume", "edit", "erase_content"])
def test_a_confirmation_is_bound_to_the_message_interpretation_and_policy(brain, change):
    original = brain.say(STORY, source_key="sketch")
    items, through = automatic_batch(brain)
    proposal = items[0]["experience"]
    candidate = USE
    if change == "source":
        proposal["source"] = "a" * 64
    elif change == "candidate":
        candidate = {**USE, "mode": "exception"}
    elif change == "pause_resume":
        paused = set_recording(*args(brain), paused=True, expected_revision=proposal["recording_revision"])
        set_recording(*args(brain), paused=False, expected_revision=paused["revision"])
    elif change == "edit":
        assert observe(brain, FIRST, "first", source_event_key="sketch", source_revision=2) == original
    else:
        forget(brain, [original], mode=change)
    proposal["confirmation"] = digest([proposal["source"], candidate])
    assert submit(brain, items, through)["experiences_indexed"] == 0


@database
def test_a_confirmed_report_loses_its_vote_after_a_note_correction(brain):
    ids = [brain.say(STORY), brain.say(SECOND, conversation="second")]
    items, through = automatic_batch(brain)
    proposal = items[0]["experience"]
    proposal["confirmation"] = digest([proposal["source"], USE])
    assert submit(brain, items, through)["experiences_indexed"] == 2
    assert histories(brain, ids)[0]["state"] == "pattern"
    assert submit(brain, items, through)["experiences_indexed"] == 0
    old = write(brain, FIRST, source_event_ids=ids[:1])
    correction = brain.say("Correction: the first sketch was Sam's.", conversation="third")
    write(brain, "Sam used charcoal.", source_event_ids=[correction], replaces=[old["note_id"]])
    assert not histories(brain, ids)


@database
@pytest.mark.parametrize("fields", [
    {"interpretation_hint": "quotation"}, {"interpretation_hint": "dream"},
    {"interpretation_hint": "roleplay"},
])
def test_an_ineligible_source_is_never_suggested_for_review(brain, fields):
    observe(brain, STORY, "today", **fields)
    item, = message_cues.pending(*args(brain), whole_conversations=True)["items"]
    assert "experience_candidate" not in item and not item["experience_eligible"]


@database
def test_an_ambiguous_or_shortened_message_cannot_authorize_a_sentence(brain):
    brain.say(FIRST + " I edited films with Ink.")
    brain.say(STORY + " The rest of the afternoon passed quietly.")
    batch = message_cues.pending(*args(brain), whole_conversations=True, item_characters=60)
    complete, truncated = batch["items"]
    assert "experience_source" in complete and "experience_source" not in truncated
    assert all("experience_candidate" not in row for row in batch["items"])


@database
@pytest.mark.parametrize("both_explicit", [False, True])
def test_host_annotations_cannot_merge_distinct_activities_on_one_object(brain, both_explicit):
    ids = [brain.say("I recorded interviews with Studio."),
           brain.say("I edited interviews with Studio.", conversation="second")]
    items, through = automatic_batch(brain)
    for i, action in enumerate(("recorded", "edited")):
        if i == 0 or both_explicit:
            proposal = items[i]["experience"]
            del proposal["source"]
            proposal.update(purpose="interviews", action=action, value="Studio", mode="use")
    assert submit(brain, items, through)["experiences_indexed"] == 2
    assert not histories(brain, ids)
