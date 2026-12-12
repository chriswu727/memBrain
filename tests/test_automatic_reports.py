"""Automatic interpretations require a current handout and an explicit, nonempty retrieval cue."""
import pytest
from test_experience_index import FIRST, SECOND, USE, args, histories, observe, submit
from test_note_lineage import forget, write
from test_timeline import Brain
from test_timeline import brain as brain

from membrain import host, message_cues
from membrain.helpers import Principal, uid
from membrain.recording_control import set_recording
from membrain.relationship import add_boundary

database = pytest.mark.integration
REVIEW = {"recording_revision": 2, "scope_generation": 3}
SOURCE = "a" * 64


class Handout:
    def __init__(self):
        self.offer = {"through_sequence": 9, "remaining": 2, "experience_review": REVIEW, "items": [
            {"sequence": 7, "text": FIRST, "experience_source": SOURCE},
            {"sequence": 9, "text": SECOND, "experience_source": "b" * 64}]}
        self.written = []

    def relationship_boundaries(self):
        return {"boundaries": []}

    def pending_message_cues(self, **options):
        return self.offer

    def write_message_cues(self, items, **options):
        self.written.extend(items)
        return {"written": len(items), "skipped": 0}


@pytest.mark.parametrize("stateful", [True, False])
def test_only_a_remembered_handout_can_authorize_a_returned_cue(stateful):
    client, state = Handout(), {} if stateful else None
    offer = host.consolidate(client, handed_out=state)
    assert SOURCE not in str(offer) and FIRST not in str(state)
    host.consolidate(client, [{"id": 7, "cues": ["art supplies"]}], offer.get("reviewed_through"), handed_out=state)
    item, = client.written  # The second message was omitted, so it gets neither a cue nor an interpretation.
    assert item["sequence"] == 7
    if stateful:
        assert item["experience"] == {"source": SOURCE, **REVIEW}
        assert state == {}
    else:
        assert "experience" not in item


@pytest.mark.parametrize("entry", [
    {"experience": None}, {"experience": "bad"}, {"experience": {"source": SOURCE, **REVIEW}},
    {"experience": {**USE, "purpose": "x" * 61}}, {"cues": []}, {"cues": ["  "]},
])
def test_explicit_opt_out_invalid_proposals_and_empty_cues_never_trigger_fallback(entry):
    client, state = Handout(), {}
    host.consolidate(client, handed_out=state)
    host.consolidate(client, [{"id": 7, "cues": ["art supplies"], **entry}], handed_out=state)
    item, = client.written
    assert "experience" not in item


def test_missing_or_unoffered_ids_cannot_borrow_a_source():
    client, state = Handout(), {}
    host.consolidate(client, handed_out=state)
    for entry in ({}, {"id": 8}):
        assert "error" in host.consolidate(client, [{**entry, "cues": ["art"]}], handed_out=state)
    assert client.written == []


@pytest.mark.parametrize("replacement", ["empty", "legacy", "missing_source"])
def test_a_new_handout_always_invalidates_the_old_source(replacement):
    client, state = Handout(), {}
    host.consolidate(client, handed_out=state)
    if replacement == "empty":
        client.offer = {"through_sequence": None, "remaining": 0, "items": []}
    elif replacement == "legacy":
        del client.offer["experience_review"]
    else:
        del client.offer["items"][0]["experience_source"]
    host.consolidate(client, handed_out=state)
    response = host.consolidate(client, [{"id": 7, "cues": ["art"]}], handed_out=state)
    if replacement == "empty":
        assert "error" in response and not client.written
    else:
        assert client.written == [{"sequence": 7, "cues": ["art"]}]


def automatic_batch(brain):
    offer = message_cues.pending(*args(brain), whole_conversations=True)
    items = [{"sequence": row["sequence"], "cues": ["art supplies"],
              "experience": {"source": row["experience_source"], **offer["experience_review"]}}
             for row in offer["items"]]
    return items, offer["through_sequence"]


@database
def test_only_exact_and_complete_handouts_get_source_keys(brain):
    brain.say(FIRST)
    brain.say("I used  charcoal for figure drawing.")
    brain.say("I used a wooden pencil for figure drawing in the studio.")
    assert all("experience_source" not in row for row in message_cues.pending(*args(brain))["items"])
    batch = message_cues.pending(*args(brain), whole_conversations=True, item_characters=50)
    assert [row["text"] for row in batch["items"] if "experience_source" in row] == [FIRST]


@database
def test_only_messages_with_an_approved_cue_count_and_replay_adds_no_evidence(brain):
    ids = [brain.say(FIRST), brain.say(SECOND, conversation="second")]
    brain.say("I used watercolors for landscapes.", conversation="third")
    brain.say("I used ink for portraits.", conversation="fourth")
    items, through = automatic_batch(brain)
    items[2]["cues"] = []
    result = submit(brain, items[:3], through)
    assert (result["written"], result["experiences_indexed"]) == (2, 2)
    history, = histories(brain, ids)
    assert history["state"] == "pattern" and [ref["event_id"] for ref in history["sources"]] == ids
    assert all(ref["automatic"] for ref in history["sources"])
    assert submit(brain, items, through)["experiences_indexed"] == 0
    assert histories(brain, ids) == [history]


@database
@pytest.mark.parametrize("change", [
    "other_owner", "other_message", "pause_resume", "generation", "boundary", "sensitive",
])
def test_the_source_must_still_belong_to_this_message_and_policy(brain, change):
    source = brain.say(FIRST)
    items, through = automatic_batch(brain)
    proposal = items[0]["experience"]
    if change == "other_owner":
        brain = Brain(brain.service, Principal(brain.principal.tenant_id, uid()))
        brain.say(FIRST)  # Same text, sequence and policy counters in another brain.
    elif change == "other_message":
        brain.say(FIRST, conversation="later")
        later, _ = automatic_batch(brain)
        proposal["source"] = later[-1]["experience"]["source"]
    elif change == "pause_resume":
        paused = set_recording(*args(brain), paused=True, expected_revision=proposal["recording_revision"])
        set_recording(*args(brain), paused=False, expected_revision=paused["revision"])
    elif change == "generation":
        proposal["scope_generation"] += 1
    elif change == "sensitive":
        write(brain, "My drawing supplies.", source_event_ids=[source], sensitive=True)
    else:
        add_boundary(*args(brain), "charcoal")
    assert submit(brain, items, through)["experiences_indexed"] == 0


@database
@pytest.mark.parametrize("change", ["edit", "suppress_recall", "erase_content"])
def test_a_disappearing_report_cannot_be_recreated_by_a_late_handout(brain, change):
    original = brain.say(FIRST, source_key="art")
    items, through = automatic_batch(brain)
    if change == "edit":
        assert observe(brain, SECOND, "first", source_event_key="art", source_revision=2) == original
    else:
        forget(brain, [original], mode=change)
    assert submit(brain, items, through)["experiences_indexed"] == 0
    if change == "edit":
        fresh, end = automatic_batch(brain)
        assert fresh[0]["experience"]["source"] != items[0]["experience"]["source"]
        assert submit(brain, fresh, end)["experiences_indexed"] == 1


@database
@pytest.mark.parametrize("explicit", [False, True])
def test_repeated_advice_never_says_the_user_switched_tools(brain, explicit):
    ids = [brain.say("老师建议我用铅笔。"), brain.say("老师建议我改用钢笔。", conversation="later")]
    items, through = automatic_batch(brain)
    if explicit:
        for item, (action, value, mode) in zip(items, [("用", "铅笔", "use"), ("改用", "钢笔", "switch")], strict=True):
            del item["experience"]["source"]
            item["experience"].update(action=action, value=value, mode=mode, purpose="老师建议")
    result = submit(brain, items, through)
    assert result["written"] == 2 and result["experiences_indexed"] == 0
    assert not histories(brain, ids)
