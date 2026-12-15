"""Cross-task criteria need independent, visible decisions and the user's own reasons."""
import pytest
from test_automatic_reports import automatic_batch
from test_experience_index import args, batch, observe, submit
from test_note_lineage import forget, write
from test_prior_experiences import cues, pending
from test_timeline import brain as brain

from membrain.relationship import add_boundary

pytestmark = pytest.mark.integration

FIRST = ("paper", "story drafts", "I needed offline access")
SECOND = ("Calibre", "cataloguing books", "It works without an internet connection")
OTHER = ("Drive", "sharing diagrams", "I valued collaboration over offline access")


def report(value, purpose, reason, stance="support"):
    exceptional = stance == "exception"
    text = f"{'Just this once ' if exceptional else ''}I used {value} for {purpose}. {reason}."
    return text, dict(value=value, purpose=purpose, action="used", mode="exception" if exceptional else "use",
                      criterion=dict(quote=reason, stance=stance))


def prepare(brain, stance=None):
    reports = [report(*FIRST), report(*SECOND)]
    if stance:
        reports.append(report(*OTHER, stance))
    ids = [brain.say(text, conversation=f"day-{n}") for n, (text, _) in enumerate(reports)]
    items, end = batch(brain, *(proposal for _, proposal in reports))
    for item in items[1:]:
        item["experience"]["criterion"]["root"] = items[0]["sequence"]
    submit(brain, items[::-1], end)
    return ids


def read(brain, ids, **options):
    return brain.timeline(event_ids=ids, experiences=True, **options)


@pytest.mark.parametrize("stance,state", [(None, "recurring"), ("counter", "mixed"), ("exception", "exception")])
def test_all_support_and_challenges_must_travel_with_the_originals(brain, stance, state):
    ids = prepare(brain, stance)
    page = read(brain, ids[::-1])
    view, = page["decision_criteria"]
    assert view["criterion_state"] == state
    assert [ref["event_id"] for ref in view["sources"]] == ids
    records = {row["event_id"]: row for row in page["items"]}
    for i, ref in enumerate(view["sources"]):
        row = records[ids[i]]
        assert (ref["revision"], ref["sequence"]) == (1, row["sequence"])
        assert ref["stance"] == ("support" if i < 2 else stance)
        assert row["text"][slice(*ref["reason"])] == (FIRST, SECOND, OTHER)[i][2]
    assert not read(brain, ids[:-1]).get("decision_criteria")
    assert not read(brain, ids, max_item_characters=10).get("decision_criteria")
    assert not read(brain, ids[:1], experience_context=True, limit=1).get("experience_context")
    for hit in ids:
        result = read(brain, [hit], experience_context=True)
        assert [row["event_id"] for row in result["items"]] == [hit]
        context = result["experience_context"]
        assert context["criterion"] == view
        assert {row["event_id"] for row in context["originals"]} == set(ids) - {hit}
    for fields in cues(brain).values():
        assert not any(source[2] in str(fields["experience"]) for source in (FIRST, SECOND, OTHER))


@pytest.mark.parametrize("fault", ["actor", "workspace", "session", "task", "choice", "unquoted",
                                   "overlap", "duplicate", "counter", "stale", "self", "automatic"])
def test_a_nonindependent_or_unverified_source_cannot_create_a_criterion(brain, fault):
    first, left = report(*FIRST)
    value, purpose, reason = SECOND
    second, right = report(FIRST[0] if fault == "choice" else value,
                           FIRST[1] if fault == "task" else purpose, reason)
    if fault == "duplicate":
        second += f" {reason}."
    fields = {"actor": {"actor_ref": "someone"}, "workspace": {"workspace_ref": "remote"}}.get(fault, {})
    ids = [brain.say(first), observe(brain, second, "first" if fault == "session" else "next", **fields)]
    items, end = batch(brain, left, right)
    proposal = items[1]["experience"]
    claim = proposal["criterion"]
    claim["root"] = end if fault == "self" else items[0]["sequence"]
    if fault == "unquoted":
        claim["quote"] = "I wanted faster backups"
    elif fault == "overlap":
        claim["quote"] = purpose
    elif fault == "counter":
        claim["stance"] = "counter"
    elif fault == "stale":
        proposal["scope_generation"] += 1
    elif fault == "automatic":
        items[0] = automatic_batch(brain)[0][0]
    submit(brain, items, end)
    assert not read(brain, ids).get("decision_criteria")
    assert not read(brain, ids[:1], experience_context=True).get("experience_context")


@pytest.mark.parametrize("fault", [None, "missing", "forged", "withdrawn"])
def test_an_earlier_decision_is_bound_to_the_actual_handout(brain, fault):
    first, left = report(*FIRST)
    second, right = report(*SECOND)
    ids = [brain.say(first)]
    submit(brain, *batch(brain, left))
    ids.append(brain.say(second, conversation="next"))
    root, = pending(brain)["earlier"]
    right["criterion"]["root"] = root["sequence"]
    if fault != "missing":
        right["prior_source"] = "0" * 64 if fault == "forged" else root["prior_source"]
    items, end = batch(brain, right)
    if fault == "withdrawn":
        forget(brain, ids[:1])
    submit(brain, items, end)
    assert bool(read(brain, ids).get("decision_criteria")) == (fault is None)


@pytest.mark.parametrize("fault", ["erase_content", "suppress_recall", "boundary", "sensitive", "correct", "revision"])
def test_withdrawing_a_witness_removes_the_projection_and_one_hit_context(brain, fault):
    ids = prepare(brain)
    assert read(brain, ids)["decision_criteria"]
    if fault == "boundary":
        add_boundary(*args(brain), "Calibre")
    elif fault == "sensitive":
        write(brain, "My book catalogue.", source_event_ids=ids[1:], sensitive=True)
    elif fault == "correct":
        note = write(brain, "My book catalogue.", source_event_ids=ids[1:])
        change = brain.say("That was my sister's catalogue.", conversation="correction")
        write(brain, "The sister catalogued her books.", source_event_ids=[change], replaces=[note["note_id"]])
    elif fault == "revision":
        with brain.service.database.transaction(brain.principal) as conn:
            conn.execute("UPDATE memory_message_cues SET event_revision=event_revision+1 "
                         "WHERE brain_id=%s AND event_id=%s", (brain.brain, ids[1]))
    else:
        forget(brain, ids[1:], mode=fault)
    assert not read(brain, ids).get("decision_criteria")
    single = read(brain, ids[:1], experience_context=True)
    assert not single.get("experience_context") and ids[1] not in str(single)
