"""Earlier experiences are read-only witnesses, never another batch of editable cues."""
import pytest
from test_activity_semantics import FIRST, SECOND, SWITCH, USE, comparisons
from test_automatic_reports import automatic_batch
from test_experience_index import args, batch, observe, submit
from test_note_lineage import forget, write
from test_timeline import brain as brain

from membrain import message_cues
from membrain.recording_control import set_recording
from membrain.relationship import add_boundary

pytestmark = pytest.mark.integration


def prior(brain, *, automatic=False):
    old = brain.say(FIRST, source_key="supplies")
    items, end = automatic_batch(brain) if automatic else batch(brain, USE)
    items[0]["cues"] = ["shopping list supplies"]
    assert submit(brain, items, end)["experiences_indexed"] == 1
    return old


def pending(brain, **options):
    return message_cues.pending(*args(brain), whole_conversations=True, include_prior=True, **options)


def proposal(brain):
    ids = [prior(brain), brain.say(SECOND, conversation="second")]
    offer = pending(brain)
    assert offer["remaining"] == 1 and [item["text"] for item in offer["items"]] == [SECOND]
    old, = offer["earlier"]
    assert old["text"] == FIRST and old["recorded_at"]
    link = dict(same_purpose_as=old["sequence"], prior_source=old["prior_source"])
    items, end = batch(brain, {**SWITCH, **link})
    return ids, items, end


def cues(brain):
    with brain.service.database.transaction(brain.principal) as conn:
        return {r["event_id"]: r for r in conn.execute(
            "SELECT * FROM memory_message_cues WHERE brain_id=%s", (brain.brain,))}


def test_short_prior_skipped_by_default_page_is_linkable_when_larger_reports_do_not_fit(brain):
    first = prior(brain)
    tasks = ["sorting books", "archiving photos", "packing dishes", "moving plants"]
    for task in tasks:
        brain.say(f"I used cardboard boxes for {task}." + " This was last winter." * 8, conversation=task)
    reports = [dict(USE, purpose=task, value="cardboard boxes") for task in tasks]
    assert submit(brain, *batch(brain, *reports))["experiences_indexed"] == 4
    new = brain.say(SECOND, conversation="next")
    page = pending(brain)["earlier"]
    assert len(page) == 4 and all(row["text"] != FIRST for row in page)
    old, = pending(brain, max_characters=200)["earlier"]
    assert old["text"] == FIRST
    assert pending(brain, item_characters=50)["earlier"] == [old]
    report = dict(SWITCH, same_purpose_as=old["sequence"], prior_source=old["prior_source"])
    submit(brain, *batch(brain, report))
    assert comparisons(brain, [first, new])[0]["reviewed_by_host"]


def test_two_reviews_bind_only_the_pair_metadata_and_count_the_new_report_once(brain):
    ids, items, end = proposal(brain)
    assert not message_cues.pending(*args(brain), whole_conversations=True).get("earlier")
    before = cues(brain)[ids[0]]
    result = submit(brain, items, end)
    assert result["written"] == result["experiences_indexed"] == 1
    assert pending(brain)["remaining"] == 0
    after = cues(brain)
    pair = after[ids[0]]["experience"].pop("review_pair")
    assert pair == after[ids[1]]["experience"]["review_pair"]
    assert after[ids[0]] == before
    change, = comparisons(brain, ids)
    assert change["reviewed_by_host"] and change["possible_state"] == "changed"
    assert [ref["event_id"] for ref in change["sources"]] == ids
    assert submit(brain, items, end)["experiences_indexed"] == 0
    assert comparisons(brain, ids) == [change]
    brain.say("I used a notebook for shopping reminders.", conversation="third")
    assert not pending(brain).get("earlier")


@pytest.mark.parametrize("fault", ["missing", "forged", "new_horizon", "clear_prior", "shared_endpoint"])
def test_invalid_links_leave_no_marker_on_either_side(brain, fault):
    ids, items, end = proposal(brain)
    link = items[0]["experience"]
    if fault == "missing":
        del link["prior_source"]
    elif fault == "forged":
        link["prior_source"] = "0" * 64
    elif fault == "clear_prior":
        items.append({"sequence": link["same_purpose_as"], "cues": []})
    else:
        ids.append(brain.say("I used a notebook for shopping reminders.", conversation="third"))
        offer = pending(brain)
        end = offer["through_sequence"]
        token = offer["earlier"][0]["prior_source"]
        assert token != link["prior_source"]
        if fault == "shared_endpoint":
            link["prior_source"] = token
            other = {**link, **USE, "purpose": "shopping reminders", "value": "notebook"}
            items.append({"sequence": end, "experience": other, "cues": ["shopping reminders"]})
    assert submit(brain, items, end)["experiences_indexed"] >= 1
    assert all("review_pair" not in row["experience"] for row in cues(brain).values())
    assert not comparisons(brain, ids)


@pytest.mark.parametrize("reason", ["automatic", "same_session", "actor", "workspace", "sensitive", "boundary"])
def test_unavailable_prior_text_never_reaches_the_handout(brain, reason):
    old = prior(brain, automatic=reason == "automatic")
    if reason == "sensitive":
        write(brain, FIRST, source_event_ids=[old], sensitive=True)
    if reason == "boundary":
        add_boundary(*args(brain), "sticky notes")
    fields = {"actor": {"actor_ref": "other"}, "workspace": {"workspace_ref": "elsewhere"}}.get(reason, {})
    observe(brain, SECOND, "first" if reason == "same_session" else "second", **fields)
    offer = pending(brain)
    assert offer["items"] and not offer.get("earlier") and FIRST not in str(offer)


@pytest.mark.parametrize("change", ["erase", "correct", "boundary", "pause_resume"])
@pytest.mark.parametrize("during_write", [False, True])
def test_prior_authority_is_rechecked_after_the_handout(brain, monkeypatch, change, during_write):
    ids, items, end = proposal(brain)

    def withdraw():
        if change == "erase":
            forget(brain, ids[:1])
        elif change == "correct":
            old = write(brain, FIRST, source_event_ids=ids[:1])
            correction = brain.say("That was my roommate.", conversation="third")
            write(brain, "The roommate used sticky notes.", source_event_ids=[correction], replaces=[old["note_id"]])
        elif change == "boundary":
            add_boundary(*args(brain), "sticky notes")
        else:
            revision = items[0]["experience"]["recording_revision"]
            paused = set_recording(*args(brain), paused=True, expected_revision=revision)
            offer = pending(brain)
            assert offer["recording_paused"] and not offer.get("earlier")
            set_recording(*args(brain), paused=False, expected_revision=paused["revision"])

    if during_write:
        monkeypatch.setattr(message_cues, "_vectors", lambda service, texts: withdraw())
    else:
        withdraw()
    submit(brain, items, end)
    assert not comparisons(brain, ids)
    assert all("review_pair" not in (row["experience"] or {}) for row in cues(brain).values())
