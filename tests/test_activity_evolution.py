"""Project the history again whenever the surviving evidence changes."""
import pytest
from test_experience_index import FIRST, USE, histories, index
from test_note_lineage import forget
from test_timeline import brain as brain

from membrain import experience_render

pytestmark = pytest.mark.integration
STOP = "I stopped using charcoal for figure drawing."
STOP_FIELDS = {**USE, "mode": "stop", "action": "stopped using"}


def test_stopped_use_needs_two_new_conversations_and_loses_support_after_erasure(brain):
    ids = [brain.say(FIRST), brain.say(STOP, conversation="stop")]
    index(brain, USE, STOP_FIELDS)
    assert histories(brain, ids)[0]["state"] == "stopped"
    for session in ("stop", "later", "later"):
        ids.append(brain.say(FIRST, conversation=session))
        index(brain, USE)
        assert histories(brain, ids)[0]["state"] == "uncertain"
    ids.append(brain.say(FIRST, conversation="another"))
    index(brain, USE)
    history, = histories(brain, ids)
    assert (history["state"], history["conversations"], history["resumed"]) == ("pattern", 2, True)
    assert [change["state"] for change in history["evolution"]] == ["stopped", "uncertain", "pattern"]
    assert [change["sequence"] for change in history["evolution"]] == [
        history["sources"][i]["sequence"] for i in (1, 2, 5)]
    items = {m["event_id"]: m for m in brain.timeline(event_ids=ids)["items"]}
    ordered = [(items[key], "- [user] " + items[key]["text"], "") for key in ids]
    notice, _ = experience_render.annotate([history], ordered, items, 512)
    assert "after an earlier stop" in notice and "Current choice unconfirmed" in notice
    assert not histories(brain, ids[2:])
    forget(brain, ids[-1:])
    after, = histories(brain, ids[:-1])
    assert after["state"] == "uncertain" and "resumed" not in after
    assert history["evolution"][-1] not in after["evolution"]


def test_a_switch_resets_support_and_exceptions_do_not_count_as_renewal(brain):
    ids = [brain.say(FIRST), brain.say(STOP, conversation="stop"),
           brain.say("Just this once I used chalk for figure drawing.", conversation="exception")]
    chalk = {**USE, "value": "chalk"}
    index(brain, USE, STOP_FIELDS, {**chalk, "mode": "exception"})
    assert histories(brain, ids)[0]["state"] == "stopped"
    ids.append(brain.say("I switched to chalk for figure drawing.", conversation="switch"))
    ids.append(brain.say("I used chalk for figure drawing.", conversation="repeat"))
    index(brain, {**chalk, "action": "switched to", "mode": "switch"}, chalk)
    history, = histories(brain, ids)
    assert history["state"] == "pattern" and "resumed" not in history
    assert [step["state"] for step in history["evolution"]] == ["stopped", "changed", "pattern"]


def test_repeating_a_stop_cannot_create_the_missing_evidence_of_use(brain):
    ids = [brain.say("I used ink for figure drawing."), brain.say(STOP, conversation="next"),
           brain.say(STOP, conversation="again")]
    index(brain, {**USE, "value": "ink"}, STOP_FIELDS, STOP_FIELDS)
    assert histories(brain, ids)[0]["state"] == "uncertain"


def test_an_unresolved_alternative_blocks_a_return(brain):
    ids = [brain.say(FIRST), brain.say(STOP, conversation="stop"),
           brain.say("I used chalk for figure drawing.", conversation="other"),
           brain.say(FIRST, conversation="third"), brain.say(FIRST, conversation="fourth")]
    index(brain, USE, STOP_FIELDS, {**USE, "value": "chalk"}, USE, USE)
    history, = histories(brain, ids)
    assert history["state"] == "uncertain" and "resumed" not in history
