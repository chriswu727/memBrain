"""A host's interpretation must stay attached to the complete, current set of original messages."""
import pytest
from test_note_lineage import forget, write
from test_timeline import brain as brain

from membrain import message_cues
from membrain.helpers import DomainError, Principal, uid
from membrain.recording_control import set_recording
from membrain.relationship import add_boundary

pytestmark = pytest.mark.integration

FIRST = "I used charcoal for figure drawing."
SECOND = "For figure drawing I used charcoal again."
USE = {"purpose": "figure drawing", "action": "used", "value": "charcoal", "mode": "use"}


def args(brain):
    return brain.service, brain.principal, brain.brain


def batch(brain, *proposals):
    offer = message_cues.pending(*args(brain), whole_conversations=True)
    items = [{"sequence": row["sequence"], "cues": ["art supplies"],
              "experience": {**offer["experience_review"], **proposal}}
             for row, proposal in zip(offer["items"], proposals, strict=True)]
    return items, offer["through_sequence"]


def submit(brain, items, through):
    return message_cues.write(*args(brain), items, reviewed_through_sequence=through)


def index(brain, *proposals):
    result = submit(brain, *batch(brain, *proposals))
    assert result["experiences_indexed"] == len(proposals), result


def histories(brain, ids, **limits):
    return brain.timeline(roles=("user",), event_ids=ids, experiences=True, **limits).get("experience_histories", [])


def pair(brain):
    ids = [brain.say(FIRST, source_key="sketch"), brain.say(SECOND, conversation="second")]
    index(brain, USE, USE)
    assert histories(brain, ids)[0]["state"] == "pattern"
    return ids


def test_evidence_offsets_recover_the_users_words_in_recording_order(brain):
    first = "我用炭笔画速写。"
    second = "画速写我又用炭笔了。"
    proposal = {"purpose": "画速写", "action": "用", "value": "炭笔", "mode": "use"}
    ids = [brain.say(first), brain.say(second, conversation="second")]
    index(brain, proposal, proposal)
    assert "experience_histories" not in brain.timeline(event_ids=ids)
    history, = histories(brain, ids[::-1])
    assert history["state"] == "pattern" and history["conversations"] == 2
    assert [ref["event_id"] for ref in history["sources"]] == ids
    rows = {row["event_id"]: row for row in brain.timeline(event_ids=ids)["items"]}
    for ref in history["sources"]:
        row = rows[ref["event_id"]]
        assert (ref["sequence"], ref["revision"], ref["mode"]) == (row["sequence"], 1, "use")
        for field in ("purpose", "action", "value"):
            start, end = ref[field]
            assert 0 <= start < end <= len(row["text"])
            assert row["text"][start:end] == proposal[field]
    with pytest.raises(DomainError):
        brain.service.timeline(Principal(brain.principal.tenant_id, uid()), brain.brain, event_ids=ids,
                               roles=("user",), experiences=True)


@pytest.mark.parametrize("text,action,value,mode,state", [
    ("I used chalk for figure drawing.", "used", "chalk", "use", "uncertain"),
    ("I switched to chalk for figure drawing.", "switched to", "chalk", "switch", "changed"),
    ("I stopped using charcoal for figure drawing.", "stopped using", "charcoal", "stop", "stopped"),
    ("Just this once I used chalk for figure drawing.", "used", "chalk", "exception", "exception"),
])
def test_a_third_report_cannot_be_omitted_to_restore_a_pattern(brain, text, action, value, mode, state):
    ids = pair(brain)
    third = brain.say(text, conversation="third")
    index(brain, {**USE, "action": action, "value": value, "mode": mode})
    all_ids = [*ids, third]
    history, = histories(brain, all_ids)
    assert history["state"] == state and [ref["event_id"] for ref in history["sources"]] == all_ids
    assert not histories(brain, ids)
    assert not histories(brain, all_ids, limit=2)
    assert not histories(brain, all_ids, max_item_characters=20)


def observe(brain, text, session, **fields):
    event = {"source_event_key": uid(), "source_revision": 1, "producer_ref": "timeline-test",
             "actor_role": "user", "actor_ref": "user", "event_kind": "message", "delivery_state": "received",
             "content": {"media_type": "text/plain", "text": text}, "interpretation_hint": "unknown",
             "occurred_time": {"start": None, "end": None, "precision": "unknown", "basis": "unknown"},
             "parent_source_event_keys": [], **fields}
    return brain.action("observe", {"idempotency_key": uid(), "events": [event]}, session)["accepted_event_ids"][0]


@pytest.mark.parametrize("session,fields", [
    ("first", {}), ("second", {"actor_ref": "another-user"}), ("second", {"workspace_ref": "Sketchbook"}),
])
def test_repetition_requires_one_actor_and_project_across_sessions(brain, session, fields):
    ids = [brain.say(FIRST), observe(brain, SECOND, session, **fields)]
    index(brain, USE, USE)
    assert not histories(brain, ids)


@pytest.mark.parametrize("text,override", [
    (FIRST, {"value": "ink"}), (FIRST, {"purpose": "charcoal for figure drawing"}),
    ("I used charcoal for figure drawing with charcoal pencils.", {}),
    ("/membrain:note " + FIRST, {}),
    ("I used charcoal for posters. Sam picked chalk for figure drawing.", {}),
    ("I stopped using charcoal for figure drawing.", {"action": "using"}),
    ("I prefer charcoal for figure drawing.", {"action": "prefer"}),
    ("I switched from charcoal to chalk for figure drawing.", {"action": "switched", "mode": "switch"}),
])
def test_unverifiable_spans_cannot_turn_an_ordinary_cue_into_evidence(brain, text, override):
    brain.say(text)
    result = submit(brain, *batch(brain, {**USE, **override}))
    assert result["written"] == 1 and result["experiences_indexed"] == 0


def test_longer_verb_quote_can_cover_a_connector_but_no_part_of_the_tool(brain):
    ids = [brain.say("I used the blue pen for line art."),
           brain.say("I used the blue pen for line art.", conversation="next")]
    use = dict(purpose="line art", action="used the", value="blue pen", mode="use")
    index(brain, use, use)
    history, = histories(brain, ids)
    assert [ref["action"] for ref in history["sources"]] == [[2, 6], [2, 6]]
    brain.say("I used the green pen for line art.", conversation="third")
    bad = dict(use, action="used the green", value="pen")
    assert submit(brain, *batch(brain, bad))["experiences_indexed"] == 0


@pytest.mark.parametrize("missing", ["sequence", "cues", "through"])
def test_only_reviewed_sequences_with_nonempty_cues_can_supply_evidence(brain, missing):
    event = brain.say(FIRST)
    items, through = batch(brain, USE)
    if missing == "sequence":
        del items[0]["sequence"]
        items[0]["event_id"] = event
    elif missing == "cues":
        items[0]["cues"] = []
    else:
        through = None
    assert submit(brain, items, through)["experiences_indexed"] == 0


@pytest.mark.parametrize("when", ["before_write", "after_write"])
def test_service_checks_boundaries_again_after_review(brain, when):
    ids = [brain.say(FIRST), brain.say(SECOND, conversation="second")]
    items, through = batch(brain, USE, USE)
    if when == "before_write":
        add_boundary(*args(brain), "charcoal")
    result = submit(brain, items, through)
    assert result["experiences_indexed"] == (0 if when == "before_write" else 2)
    if when == "after_write":
        add_boundary(*args(brain), "charcoal")
    assert not histories(brain, ids)


@pytest.mark.parametrize("stale", ["replay", "pause_resume", "scope"])
def test_a_review_cannot_be_applied_after_authority_changes(brain, stale):
    brain.say(FIRST)
    items, through = batch(brain, USE)
    if stale == "replay":
        submit(brain, [], through)
    elif stale == "scope":
        items[0]["experience"]["scope_generation"] += 1
    else:
        revision = items[0]["experience"]["recording_revision"]
        paused = set_recording(*args(brain), paused=True, expected_revision=revision)
        with pytest.raises(DomainError) as exc:
            submit(brain, items, through)
        assert exc.value.code == "recording_paused"
        set_recording(*args(brain), paused=False, expected_revision=paused["revision"])
    assert submit(brain, items, through)["experiences_indexed"] == 0


def test_a_note_correction_withdraws_support_while_the_original_message_still_exists(brain):
    ids = pair(brain)
    old = write(brain, FIRST, source_event_ids=[ids[0]])
    correction = brain.say("Correction: that was my teacher's sketch.", conversation="third")
    write(brain, "The teacher used charcoal.", source_event_ids=[correction], replaces=[old["note_id"]])
    assert len(brain.timeline(event_ids=ids)["items"]) == 2
    assert not histories(brain, ids)


@pytest.mark.parametrize("change", ["erase_content", "suppress_recall", "edit"])
def test_removing_a_source_clears_its_index_entry_and_withdraws_the_hint(brain, change):
    ids = pair(brain)
    if change == "edit":
        assert observe(brain, "I used chalk for figure drawing.", "first",
                       source_event_key="sketch", source_revision=2) == ids[0]
    else:
        forget(brain, ids[:1], mode=change)
    assert not histories(brain, ids)
    with brain.service.database.transaction(brain.principal) as conn:
        rows = conn.execute("SELECT event_id FROM memory_message_cues WHERE brain_id=%s AND experience IS NOT NULL",
                            (brain.brain,)).fetchall()
    assert [row["event_id"] for row in rows] == ids[1:]


def test_a_late_review_cannot_erase_or_replace_an_interpretation(brain):
    ids = [brain.say(FIRST), brain.say(SECOND, conversation="second")]
    items, through = batch(brain, USE, USE)
    assert submit(brain, items, through)["experiences_indexed"] == 2
    items[0]["cues"] = []
    items[1]["experience"]["mode"] = "switch"
    assert submit(brain, items, through)["experiences_indexed"] == 0
    assert histories(brain, ids)[0]["state"] == "pattern"
    message_cues.write(*args(brain), [{"event_id": ids[0], "cues": []}])
    assert not histories(brain, ids)


def test_a_visible_but_unannotated_counterexample_withholds_the_hint_until_review(brain):
    ids = pair(brain)
    third = brain.say("I switched to chalk for figure drawing.", conversation="third")
    assert not histories(brain, [*ids, third])
    assert not histories(brain, ids)  # The new report missed both review and search.
    index(brain, {**USE, "value": "chalk", "action": "switched to", "mode": "switch"})
    assert histories(brain, [*ids, third])[0]["state"] == "changed"


def test_an_unrelated_hit_does_not_silence_a_complete_history(brain):
    ids = pair(brain)
    other = brain.say("I used pencils for posters.", conversation="third")
    assert histories(brain, [*ids, other])[0]["state"] == "pattern"


def test_after_switch_support_starts_again_and_exceptions_never_add_a_vote(brain):
    ids = pair(brain)
    chalk = {**USE, "value": "chalk"}
    for session, text, fields, expected in [
        ("third", "I switched to chalk for figure drawing.",
         {**chalk, "action": "switched to", "mode": "switch"}, ("changed", 1)),
        ("fourth", "Just once I used charcoal for figure drawing.", {**USE, "mode": "exception"}, ("changed", 1)),
        ("fifth", "I used chalk for figure drawing.", chalk, ("exception", 2)),
    ]:
        ids.append(brain.say(text, conversation=session))
        index(brain, fields)
        history, = histories(brain, ids)
        assert (history["state"], history["conversations"]) == expected
        assert [s["event_id"] for s in history["sources"]] == ids


def test_recent_mentions_are_only_a_veto_and_stay_inside_the_same_scope(brain):
    ids = pair(brain)
    other = observe(brain, "I used chalk for figure drawing.", "third", workspace_ref="elsewhere")
    assert histories(brain, ids)[0]["state"] == "pattern"
    brain.say("What did I use for figure drawing?", conversation="fourth")
    assert histories(brain, ids)[0]["state"] == "pattern"
    same = brain.say("I stopped using charcoal for figure drawing.", conversation="fifth")
    page = brain.timeline(roles=("user",), event_ids=ids, experiences=True)
    assert "experience_histories" not in page
    assert other not in str(page) and same not in str(page) and "stopped" not in str(page)
    forget(brain, [same], mode="erase_content")
    assert histories(brain, ids)[0]["state"] == "pattern"
