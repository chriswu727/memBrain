"""Automatic activity inference is gated before encoding and rechecked before persistence."""
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from test_automatic_reports import automatic_batch
from test_experience_comparisons import MODEL, Encoder
from test_experience_index import FIRST, USE, args, histories, observe, submit
from test_note_lineage import forget, write
from test_timeline import brain as brain

from membrain import activity_semantics, host, local_embeddings, message_cues, relationship
from membrain.helpers import DomainError
from membrain.recording_control import set_recording

pytestmark = pytest.mark.integration
LEFT = "At art school I used charcoal for figure drawing."
RIGHT = "Back home I used charcoal for figure drawing."
DRAFT = "The studio was quiet. " + FIRST


@pytest.fixture(scope="module")
def encoder():
    path = local_embeddings.installed(Path(MODEL)) if MODEL else None
    real = path and local_embeddings.runtime_available()
    with (local_embeddings.LocalEmbeddingProvider(path) if real else Encoder()) as provider:
        yield provider


@pytest.fixture
def infer(brain, encoder, monkeypatch):
    brain.service.embedding_provider = encoder
    monkeypatch.setattr(encoder, "activity_inference", True, raising=False)
    stub = Mock(return_value=USE.copy())
    monkeypatch.setattr(activity_semantics, "infer", stub)
    return stub


def semantic_batch(brain):
    items, end = automatic_batch(brain)
    for item in items:
        item["experience"]["semantic"] = True
    return items, end


@pytest.mark.parametrize("change", ["erase", "correction"])
def test_semantic_sources_are_revocable_and_do_not_require_inference_on_read(brain, infer, encoder, change):
    ids = [brain.say(LEFT), brain.say(RIGHT, conversation="second")]
    items, end = semantic_batch(brain)
    assert submit(brain, items, end)["experiences_indexed"] == 2
    assert infer.call_count == 2 and {call.args[1] for call in infer.call_args_list} == {LEFT, RIGHT}
    infer.reset_mock()
    history, = histories(brain, ids)
    assert history["state"] == "pattern"
    assert [ref["event_id"] for ref in history["sources"]] == ids
    assert all(ref["semantic"] and ref["automatic"] for ref in history["sources"])
    encoder.activity_inference = False
    assert not histories(brain, ids)
    encoder.activity_inference = True
    assert histories(brain, ids) == [history]
    assert submit(brain, items, end)["experiences_indexed"] == 0
    if change == "erase":
        forget(brain, ids[:1])
    else:
        note = write(brain, FIRST, source_event_ids=ids[:1])
        correction = brain.say("Correction. My first sketch was in ink.", conversation="third")
        write(brain, "The first sketch was in ink.", source_event_ids=[correction], replaces=[note["note_id"]])
    assert not histories(brain, ids)
    assert submit(brain, items, end)["experiences_indexed"] == 0
    infer.assert_not_called()


def test_only_an_eligible_cue_without_a_literal_reading_uses_inference(brain, infer, encoder):
    for text in (LEFT, RIGHT, FIRST, DRAFT, "In class I used charcoal for figure drawing.", "At home  " + FIRST):
        brain.say(text)
    client = SimpleNamespace(relationship_boundaries=partial(relationship.relationship_boundaries, *args(brain)),
                             pending_message_cues=partial(message_cues.pending, *args(brain)),
                             write_message_cues=partial(message_cues.write, *args(brain)))
    state = {}
    messages = host.consolidate(client, handed_out=state)["messages"]
    assert messages[3]["candidate"] == USE and "activity" not in messages[5]
    cues = [{"id": m["id"], "cues": ["user art supplies"]} for m in messages]
    cues[1]["experience"] = None
    cues[3]["experience"] = "confirm"
    cues[4]["experience"] = USE
    result = host.consolidate(client, cues, handed_out=state)
    assert (result["indexed"], result["experiences_indexed"]) == (6, 4)
    infer.assert_called_once_with(encoder, LEFT)


@pytest.mark.parametrize("change", [
    "source", "generation", "empty", "sensitive", "boundary", "paused", "edit", "disabled",
])
def test_invalid_authority_withholds_text_from_inference(brain, infer, change):
    source = brain.say(LEFT, source_key="art")
    items, end = semantic_batch(brain)
    proposal = items[0]["experience"]
    if change == "source":
        proposal["source"] = "b" * 64
    elif change == "disabled":
        brain.service.embedding_provider.activity_inference = False
    elif change == "generation":
        proposal["scope_generation"] += 1
    elif change == "empty":
        items[0]["cues"] = []
    elif change == "sensitive":
        write(brain, "Art school memories.", source_event_ids=[source], sensitive=True)
    elif change == "boundary":
        relationship.add_boundary(*args(brain), "charcoal")
    elif change == "edit":
        observe(brain, RIGHT, "first", source_event_key="art", source_revision=2)
    if change == "paused":
        set_recording(*args(brain), paused=True, expected_revision=proposal["recording_revision"])
        with pytest.raises(DomainError) as error:
            submit(brain, items, end)
        assert error.value.code == "recording_paused"
    else:
        assert submit(brain, items, end)["experiences_indexed"] == 0
    infer.assert_not_called()


def test_an_invalid_horizon_is_rejected_before_inference(brain, infer):
    brain.say(LEFT)
    items, end = semantic_batch(brain)
    with pytest.raises(DomainError, match="beyond the recorded messages"):
        submit(brain, items, end + 1)
    infer.assert_not_called()


def test_partial_names_do_not_establish_a_difference_or_an_equivalence(brain, infer):
    ids = [brain.say(LEFT), brain.say("At home I used white charcoal for figure drawing.", conversation="second")]
    infer.side_effect = [USE, {**USE, "value": "white charcoal"}]
    assert submit(brain, *semantic_batch(brain))["experiences_indexed"] == 2
    assert not histories(brain, ids)


@pytest.mark.parametrize("change", ["erase", "boundary"])
def test_the_source_can_be_withdrawn_during_inference(brain, infer, change):
    source = brain.say(LEFT)
    completed = []

    def interrupt(provider, text):
        if change == "erase":
            forget(brain, [source])
        else:
            relationship.add_boundary(*args(brain), "charcoal")
        completed.append(text)
        return USE.copy()

    infer.side_effect = interrupt
    assert submit(brain, *semantic_batch(brain))["experiences_indexed"] == 0
    assert completed == [LEFT]


@pytest.mark.parametrize("response", [RuntimeError("Encoder unavailable"), {**USE, "value": "invented"}])
def test_failed_or_ungrounded_inference_keeps_the_original_and_cue(brain, infer, response):
    event = brain.say(LEFT)
    infer.side_effect = [response]
    result = submit(brain, *semantic_batch(brain))
    infer.assert_called_once()
    assert (result["written"], result["experiences_indexed"]) == (1, 0)
    assert brain.timeline(event_ids=[event])["items"][0]["text"] == LEFT
