"""An offer invites independent review. It never supplies a semantic decision."""
import pytest
from test_activity_semantics import FIRST, SECOND, SWITCH, USE, comparisons
from test_anchor_integrity import LATER, start
from test_experience_index import batch, submit
from test_note_lineage import forget
from test_prior_experiences import pending
from test_timeline import brain as brain

from membrain.helpers import uid

pytestmark = pytest.mark.integration


def distractors(brain, tasks):
    for task in tasks:
        brain.say(f"I used paper for {task}.", conversation=task)
    records, end = batch(brain, *(dict(USE, value="paper", purpose=purpose) for purpose in tasks))
    assert submit(brain, records, end)["experiences_indexed"] == len(tasks)


def test_an_earlier_host_cue_can_bridge_languages_but_cannot_link_a_report(brain):
    original = brain.say(FIRST)
    records, end = batch(brain, USE)
    records[0]["cues"] = ["购物清单 笺记"]
    submit(brain, records, end)
    distractors(brain, ["packing", "sketches", "outlines", "models", "stencils"])
    new = brain.say("我改用白板来做购物清单。", conversation="later")
    offer = pending(brain)
    assert len(offer["earlier"]) == 4 and offer["earlier"][0]["text"] == FIRST
    assert "笺记" not in str(offer)
    submit(brain, *batch(brain, dict(SWITCH, purpose="做购物清单")))
    assert not comparisons(brain, [original, new])


def test_later_member_can_suggest_the_original_but_cannot_replace_it(brain):
    ids, root = start(brain)
    distractors(brain, ["packing", "sketches", "outlines", "models", "stencils"])
    brain.say(LATER[1][0], conversation="later")
    offer = pending(brain)
    assert len(offer["earlier"]) == 3 and offer["anchors"][0]["sequence"] == root
    assert offer["anchors"][0]["text"] == FIRST and SECOND not in str(offer)
    forget(brain, ids[1:])
    assert not pending(brain).get("anchors")


def test_fresh_tasks_share_a_fixed_budget_even_when_one_has_many_matches(brain):
    tasks = ["cataloguing", "packing small models", "packing large models", "packing toy models",
             "packing wooden models", "packing tiny models"]
    distractors(brain, tasks)
    brain.say("I switched to crates for packing toy models.", conversation="move")
    brain.say("I switched to a spreadsheet for cataloguing.", conversation="files")
    old = pending(brain)["earlier"]
    assert len(old) == 4
    assert "cataloguing" in old[1]["text"] and "toy models" in old[0]["text"]


def test_an_unpaired_original_can_survive_long_unrelated_traffic(brain):
    original = brain.say(FIRST)
    records, end = batch(brain, USE)
    submit(brain, records, end)
    noise = {"source_revision": 1, "producer_ref": "timeline-test", "actor_role": "assistant",
             "actor_ref": "assistant", "event_kind": "message", "delivery_state": "delivered",
             "content": {"media_type": "text/plain", "text": "OK."}, "interpretation_hint": "unknown",
             "occurred_time": {"start": None, "end": None, "precision": "unknown", "basis": "unknown"},
             "parent_source_event_keys": []}
    brain.action("observe", {"idempotency_key": uid(),
                             "events": [dict(noise, source_event_key=uid()) for _ in range(130)]})
    brain.say("Thanks.", conversation="later")
    submit(brain, [], pending(brain)["through_sequence"])
    brain.say("I moved house.", conversation="new")
    assert not pending(brain).get("earlier")
    new = brain.say("I switched to paper for grocery reminders.", conversation="another")
    old, = pending(brain)["earlier"]
    assert old["text"] == FIRST
    records, end = batch(brain, USE, dict(SWITCH, action="switched to", purpose="grocery reminders",
                                        value="paper", same_purpose_as=old["sequence"], prior_source=old["prior_source"]))
    submit(brain, records[1:], end)
    assert comparisons(brain, [original, new])[0]["possible_state"] == "changed"


def test_a_new_tool_shared_by_other_tasks_cannot_displace_the_best_task_match(brain):
    brain.say("I used chalk for mapping tide pools.")
    submit(brain, *batch(brain, dict(USE, purpose="mapping tide pools", value="chalk")))
    distractors(brain, ["packing", "sketches", "outlines", "models", "stencils"])
    brain.say("I switched to paper for mapping the tide pools.", conversation="next")
    assert "mapping tide pools" in pending(brain)["earlier"][0]["text"]


def test_shared_phrasing_does_not_hide_a_named_choice_or_authorize_a_link(brain):
    brain.say(FIRST)
    submit(brain, *batch(brain, USE))
    distractors(brain, [f"weekly rehearsal planning in {place}"
                        for place in ("Paris", "Tokyo", "Seoul", "Beijing", "Toronto")])
    brain.say("I stopped using sticky notes for weekly rehearsal planning.", conversation="later")
    old = pending(brain)["earlier"]
    assert len(old) == 4 and any(row["text"] == FIRST for row in old)
