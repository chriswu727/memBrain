"""Recompute a comparison from current evidence when a reported choice is challenged."""
import pytest
from test_activity_evolution import STOP, STOP_FIELDS
from test_experience_continuity_access import CHOICES, EXCEPTION, SWITCH, lookup
from test_experience_index import FIRST, USE, histories, index, pair
from test_note_lineage import forget
from test_timeline import brain as brain

pytestmark = pytest.mark.integration
OTHER = "I used chalk for figure drawing."
CHALK = dict(USE, value="chalk")


def sequences(history):
    return [item["sequence"] for item in history["sources"]]


def test_a_single_contrary_report_reopens_a_pattern_without_asserting_a_switch(brain):
    ids = pair(brain)
    assert "choice_evidence" not in histories(brain, ids)[0]
    ids.append(brain.say(OTHER, conversation="different"))
    index(brain, CHALK)
    change, = histories(brain, ids)
    a, b, c = sequences(change)
    assert change["state"] == "uncertain"
    assert change["choice_evidence"] == {"uses": [[a, b], [c]]}
    for hit in ids:
        page = lookup(brain, hit)
        assert [row["event_id"] for row in page["items"]] == [hit]
        assert page["experience_context"]["history"] == change
    assert "experience_context" not in lookup(brain, ids[0], limit=2)
    forget(brain, ids[-1:])
    restored, = histories(brain, ids[:-1])
    assert restored["state"] == "pattern" and "choice_evidence" not in restored
    assert "experience_context" not in lookup(brain, ids[0])


@pytest.mark.parametrize("text,fields,state", [
    (STOP, STOP_FIELDS, "stopped"), (SWITCH, CHOICES[1], "changed"),
])
def test_only_an_explicit_decision_resolves_the_conflict_and_erasing_it_reopens_review(brain, text, fields, state):
    ids = pair(brain)
    ids.extend(brain.say(OTHER, conversation=session) for session in ("third", "fourth"))
    index(brain, CHALK, CHALK)
    conflict, = histories(brain, ids)
    assert conflict["state"] == "uncertain"
    seq = sequences(conflict)
    assert conflict["choice_evidence"] == {"uses": [seq[:2], seq[2:]]}
    decision = brain.say(text, conversation="decision")
    index(brain, fields)
    result, = histories(brain, [*ids, decision])
    assert result["state"] == state and not result.get("resumed")
    assert result["conversations"] == 1
    assert result["choice_evidence"] == {"uses": [seq[:2], seq[2:]], "decision": sequences(result)[-1]}
    assert lookup(brain, ids[0])["experience_context"]["history"] == result
    forget(brain, [decision])
    assert lookup(brain, ids[-1])["experience_context"]["history"] == conflict


def test_a_temporary_exception_stays_visible_without_changing_the_pattern(brain):
    ids = pair(brain)
    ids.append(brain.say(EXCEPTION, conversation="exception"))
    ids.append(brain.say(FIRST, conversation="again"))
    index(brain, CHOICES[2], USE)
    result, = histories(brain, ids)
    assert result["state"] == "exception"
    evidence = result["choice_evidence"]
    a, b, once, last = sequences(result)
    uses, = evidence["uses"]
    assert len(set(uses)) == 2 and set(uses) <= {a, b, last}
    assert evidence["exception"] == once and "decision" not in evidence
    assert lookup(brain, ids[0])["experience_context"]["history"] == result


def test_repeating_a_contrary_report_in_one_session_cannot_manufacture_support(brain):
    ids = pair(brain)
    ids.extend(brain.say(OTHER, conversation="one-visit") for _ in range(2))
    index(brain, CHALK, CHALK)
    result, = histories(brain, ids)
    assert result["state"] == "uncertain"
    a, b, c, d = sequences(result)
    prior, later = result["choice_evidence"]["uses"]
    assert prior == [a, b] and later in ([c], [d])


def test_stopping_a_parallel_choice_does_not_invent_a_return(brain):
    from test_experience_continuity_access import STOP as STOP_CHALK

    ids = pair(brain)
    for n, (text, fields) in enumerate(((OTHER, CHALK), (OTHER, CHALK), (FIRST, USE),
                                        (STOP_CHALK, CHOICES[3]), (FIRST, USE), (FIRST, USE))):
        ids.append(brain.say(text, conversation=f"day-{n}"))
        index(brain, fields)
        if n == 3:
            assert histories(brain, ids)[0]["state"] == "stopped"
    history, = histories(brain, ids)
    assert history["state"] == "uncertain" and not history.get("resumed")


def test_stop_cites_its_actual_support_and_replays_only_with_originals(brain, monkeypatch):
    from test_compact_return import RankedHits

    from membrain import experience_render

    ids = pair(brain)
    ids.append(brain.say(FIRST, conversation="decision"))
    ids.append(brain.say(OTHER, conversation="alternate"))
    ids.append(brain.say(STOP, conversation="decision"))
    index(brain, USE, CHALK, STOP_FIELDS)
    history, = histories(brain, ids)
    assert history["choice_evidence"]["uses"][0] == sequences(history)[:2]
    client = RankedHits(brain, monkeypatch)
    prompt = client.context(ids[:1])
    assert "E5 reports stopping the choice in E1 and E2" in prompt and "Do not assume a replacement" in prompt
    assert "Current choice unconfirmed" in prompt and client.traces[-1] == ids
    clipped = client.context(ids[:1], limit=len(prompt) - 1)
    assert FIRST in clipped and STOP not in clipped and client.traces[-1] == ids[:1]
    witnesses = {m["event_id"]: m for m in brain.timeline(event_ids=ids)["items"]}
    rows = [(witnesses[key], "- [user] " + witnesses[key]["text"], "") for key in ids]
    history["choice_evidence"]["decision"] = sequences(history)[1]
    assert not experience_render.annotate([history], rows, witnesses, 1000)[0]


def test_a_single_post_stop_use_is_not_a_conflict_between_different_choices(brain, monkeypatch):
    from test_compact_return import RankedHits

    ids = [brain.say(FIRST), brain.say(STOP, conversation="stop"), brain.say(FIRST, conversation="new")]
    index(brain, USE, STOP_FIELDS, USE)
    prompt = RankedHits(brain, monkeypatch).context(ids[:1])
    assert "no clear resolution" in prompt and "differing choices" not in prompt


def test_a_reviewed_contrast_in_different_words_stays_conditional(brain, monkeypatch):
    from test_compact_return import RankedHits
    from test_experience_index import batch, submit

    ids = [brain.say(FIRST), brain.say("I used charcoal for life studies.", conversation="second"),
           brain.say("I used chalk for sketching poses.", conversation="third")]
    items, end = batch(brain, USE, dict(USE, purpose="life studies"), dict(CHALK, purpose="sketching poses"))
    items[0]["experience"]["same_task"] = [item["sequence"] for item in items[1:]]
    submit(brain, items, end)
    change = lookup(brain, ids[0])["experience_context"]["comparison"]
    assert change["reviewed_by_host"] and change["possible_state"] == "uncertain"
    client = RankedHits(brain, monkeypatch)
    prompt = client.context(ids[:1])
    assert "If the purposes match" in prompt and "Check before relying on a default" in prompt
    assert client.traces[-1] == ids
