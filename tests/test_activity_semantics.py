"""A host can suggest that two tasks match. Only the current originals support the comparison."""
import pytest
from test_experience_index import args, batch, observe, submit
from test_note_lineage import forget, write
from test_timeline import brain as brain

from membrain import message_cues
from membrain.helpers import DomainError
from membrain.recording_control import set_recording
from membrain.relationship import add_boundary

pytestmark = pytest.mark.integration

FIRST = "I used sticky notes for grocery lists."
SECOND = "我改用白板来列出要买的东西。"
USE = dict(purpose="grocery lists", action="used", value="sticky notes", mode="use")
SWITCH = dict(purpose="列出要买的东西", action="改用", value="白板", mode="switch")


def pair(brain, session="second", **fields):
    ids = [brain.say(FIRST, source_key="supplies"), observe(brain, SECOND, session, **fields)]
    items, end = batch(brain, USE, SWITCH)
    items[1]["experience"]["same_purpose_as"] = items[0]["sequence"]
    return ids, items, end


def comparisons(brain, ids, **options):
    page = brain.timeline(event_ids=ids, experiences=True, **options)
    assert "experience_histories" not in page
    return page.get("experience_comparisons", [])


def test_review_links_different_words_without_claiming_an_equivalence(brain):
    ids, items, end = pair(brain)
    assert submit(brain, items[::-1], end)["experiences_indexed"] == 2
    change, = comparisons(brain, ids[::-1])
    assert change["reviewed_by_host"] is True and change["possible_state"] == "changed"
    assert "state" not in change
    assert [ref["event_id"] for ref in change["sources"]] == ids
    for ref, text, proposal in zip(change["sources"], (FIRST, SECOND), (USE, SWITCH), strict=True):
        assert "automatic" not in ref and ref["mode"] == proposal["mode"]
        for field in ("purpose", "action", "value"):
            assert text[slice(*ref[field])] == proposal[field]
    assert not comparisons(brain, ids[:1])
    assert not comparisons(brain, ids, max_item_characters=10)
    assert submit(brain, items, end)["experiences_indexed"] == 0
    assert comparisons(brain, ids) == [change]


@pytest.mark.parametrize("session,fields", [
    ("first", {}), ("second", {"actor_ref": "other"}), ("second", {"workspace_ref": "elsewhere"}),
])
def test_a_link_cannot_cross_people_projects_or_use_one_session_twice(brain, session, fields):
    ids, items, end = pair(brain, session, **fields)
    assert submit(brain, items, end)["experiences_indexed"] == 2
    assert not comparisons(brain, ids)


@pytest.mark.parametrize("invalid", ["missing", "self", "forward", "unknown", "bool", "automatic", "duplicate",
                                     "stale", "no_cue", "fabricated"])
def test_a_link_needs_two_independently_reviewed_messages_in_this_batch(brain, invalid):
    ids, items, end = pair(brain)
    old, new = (item["experience"] for item in items)
    if invalid == "missing":
        del new["same_purpose_as"]
    elif invalid == "forward":
        del new["same_purpose_as"]
        old["same_purpose_as"] = items[1]["sequence"]
    elif invalid in ("self", "unknown", "bool"):
        new["same_purpose_as"] = {"self": items[1]["sequence"], "unknown": -1, "bool": True}[invalid]
    elif invalid == "automatic":
        from test_automatic_reports import automatic_batch

        items[0] = automatic_batch(brain)[0][0]
    elif invalid == "duplicate":
        items.append(items[0].copy())
    elif invalid == "stale":
        old["scope_generation"] += 1
    elif invalid == "no_cue":
        items[0]["cues"] = []
    else:
        old["value"] = "imaginary"
    assert submit(brain, items, end)["written"] >= 1
    assert not comparisons(brain, ids)
    # A new review of an already consumed batch cannot attach the missing link.
    assert submit(brain, items[:2], end)["experiences_indexed"] == 0


@pytest.mark.parametrize("target", [0, 1])
def test_no_chains_or_shared_endpoints(brain, target):
    ids, _, _ = pair(brain)
    ids.append(brain.say("I used a notebook for shopping reminders.", conversation="third"))
    items, end = batch(brain, USE, SWITCH, {**USE, "purpose": "shopping reminders", "value": "notebook"})
    items[1]["experience"]["same_purpose_as"] = items[0]["sequence"]
    items[2]["experience"]["same_purpose_as"] = items[target]["sequence"]
    assert submit(brain, items, end)["experiences_indexed"] == 3
    assert not comparisons(brain, ids)


@pytest.mark.parametrize("change", ["erase", "hide", "edit", "correction", "boundary", "sensitive", "new_report"])
def test_a_retained_half_cannot_recreate_the_comparison(brain, change):
    ids, items, end = pair(brain)
    submit(brain, items, end)
    assert comparisons(brain, ids)
    if change in ("erase", "hide"):
        forget(brain, ids[:1], mode="erase_content" if change == "erase" else "suppress_recall")
    elif change == "edit":
        observe(brain, "I used paper for grocery lists.", "first", source_event_key="supplies", source_revision=2)
    elif change == "correction":
        old = write(brain, FIRST, source_event_ids=ids[:1])
        correction = brain.say("Correction. That was my roommate.", conversation="third")
        write(brain, "The roommate used sticky notes.", source_event_ids=[correction], replaces=[old["note_id"]])
    elif change == "boundary":
        add_boundary(*args(brain), "sticky notes")
    elif change == "sensitive":
        write(brain, FIRST, source_event_ids=ids[:1], sensitive=True)
    else:
        brain.say("I stopped using sticky notes for grocery lists.", conversation="third")
    assert not comparisons(brain, ids)


@pytest.mark.parametrize("change", ["erase", "boundary"])
def test_withdrawn_during_cue_preparation(brain, monkeypatch, change):
    ids, items, end = pair(brain)

    def interrupt(service, texts):
        if change == "erase":
            forget(brain, ids[:1])
        else:
            add_boundary(*args(brain), "sticky notes")

    monkeypatch.setattr(message_cues, "_vectors", interrupt)
    assert submit(brain, items, end)["experiences_indexed"] < 2
    assert not comparisons(brain, ids)


def test_invalid_horizon_and_paused_recording_reject_the_review(brain):
    ids, items, end = pair(brain)
    with pytest.raises(DomainError, match="beyond the recorded messages"):
        submit(brain, items, end + 1)
    revision = items[0]["experience"]["recording_revision"]
    set_recording(*args(brain), paused=True, expected_revision=revision)
    with pytest.raises(DomainError) as error:
        submit(brain, items, end)
    assert error.value.code == "recording_paused"
    assert not comparisons(brain, ids)
