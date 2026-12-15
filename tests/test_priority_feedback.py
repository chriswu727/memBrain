"""Direct feedback revises a cited priority without posing as another choice."""
import pytest
from test_decision_criteria import FIRST, OTHER, SECOND, prepare, read, report
from test_decision_discovery import discover
from test_experience_index import args, batch, observe, submit
from test_note_lineage import forget, write
from test_prior_experiences import cues, pending
from test_timeline import brain as brain

from membrain.relationship import add_boundary

pytestmark = pytest.mark.integration

WORDS = {
    "confirm": "I still prefer working offline whenever possible.",
    "limit": "我只在出差时才优先考虑离线功能。",
    "replace": "I now prioritize collaboration over offline access.",
    "reject": "Offline access was never a general priority for me.",
}


def feedback(offer, root, kind):
    row = offer["items"][-1]
    claim = dict(root=root["sequence"], kind=kind, quote=WORDS[kind])
    proposal = dict(offer["experience_review"], source=row["experience_source"], feedback=claim)
    if "prior_source" in root:
        proposal["prior_source"] = root["prior_source"]
    return dict(sequence=row["sequence"], cues=["offline preference"], experience=proposal)


def append_feedback(brain, ids, kind):
    ids.append(brain.say(WORDS[kind], conversation=f"reply-{len(ids)}"))
    offer = pending(brain)
    root, = [row for row in offer["earlier"] if "reason" in row]
    submit(brain, [feedback(offer, root, kind)], offer["through_sequence"])


@pytest.mark.parametrize("kind,state", [("confirm", "confirmed"), ("limit", "conditional"),
                                        ("replace", "revised"), ("reject", "withdrawn")])
def test_feedback_is_an_original_and_must_accompany_every_projection(brain, kind, state):
    ids = prepare(brain, "counter" if kind == "confirm" else None)
    append_feedback(brain, ids, kind)
    page = read(brain, ids)
    view, = page["decision_criteria"]
    assert view["criterion_state"] == state
    assert [ref["event_id"] for ref in view["sources"]] == ids
    ref = view["sources"][-1]
    assert (ref["mode"], ref["stance"], ref["revision"]) == ("feedback", kind, 1)
    assert {"purpose", "action", "value"}.isdisjoint(ref)
    assert ref["sequence"] == page["items"][0]["sequence"]
    assert page["items"][0]["text"][slice(*ref["reason"])] == WORDS[kind]
    assert WORDS[kind] not in str(cues(brain)[ids[-1]]["experience"])
    assert not read(brain, ids[:-1]).get("decision_criteria")
    example, = discover(brain)
    assert example["criterion"] == view
    for hit in (ids[0], ids[-1]):
        context = read(brain, [hit], experience_context=True)["experience_context"]
        assert context["criterion"] == view
        assert {item["event_id"] for item in context["originals"]} == set(ids) - {hit}


@pytest.mark.parametrize("case", ["valid", "missing_support", "wrong_actor", "wrong_project"])
def test_same_batch_feedback_cannot_supply_a_second_vote_or_cross_scope(brain, case):
    reports = [report(*FIRST), report(*SECOND)][:1 if case == "missing_support" else 2]
    ids = [brain.say(text, conversation=f"use-{i}") for i, (text, _) in enumerate(reports)]
    scope = {"wrong_actor": {"actor_ref": "guest"}, "wrong_project": {"workspace_ref": "other"}}.get(case, {})
    ids.append(observe(brain, WORDS["limit"], "reply", **scope))
    offer = pending(brain)
    root = offer["items"][0]
    if len(reports) == 2:
        reports[1][1]["criterion"]["root"] = root["sequence"]
    items = [dict(sequence=row["sequence"], cues=["tools"], experience={**offer["experience_review"], **proof})
             for row, (_, proof) in zip(offer["items"][:-1], reports, strict=True)]
    items.append(feedback(offer, root, "limit"))
    submit(brain, items[::-1], offer["through_sequence"])
    views = read(brain, ids).get("decision_criteria", [])
    if case == "valid":
        assert views[0]["criterion_state"] == "conditional"
    elif case == "missing_support":
        assert not views
    else:
        assert ids[-1] not in str(views) and not cues(brain)[ids[-1]]["experience"]


@pytest.mark.parametrize("fault", ["source", "prior_source", "root", "quote", "stale", "question"])
def test_invalid_or_unbound_feedback_cannot_change_the_prior_evidence(brain, fault):
    ids = prepare(brain)
    text = "Should I prefer offline access?" if fault == "question" else WORDS["replace"]
    new = brain.say(text, conversation="reply")
    offer = pending(brain)
    root, = [r for r in offer["earlier"] if "reason" in r]
    item = feedback(offer, root, "replace")
    proposal = item["experience"]
    if fault in ("source", "prior_source"):
        proposal[fault] = "0" * 64
    elif fault == "root":
        proposal["feedback"]["root"] = item["sequence"]
    elif fault == "stale":
        proposal["scope_generation"] += 1
    else:
        proposal["feedback"]["quote"] = text if fault == "question" else WORDS["limit"]
    saved = submit(brain, [item], offer["through_sequence"])
    assert saved["written"] == 1 and saved["linked_feedback"] == []
    assert not cues(brain)[new]["experience"]
    assert read(brain, ids)["decision_criteria"][0]["criterion_state"] == "recurring"


def test_latest_feedback_supersedes_the_earlier_reading_but_keeps_its_source(brain):
    ids = prepare(brain)
    append_feedback(brain, ids, "confirm")
    assert discover(brain)[0]["criterion"]["criterion_state"] == "confirmed"
    append_feedback(brain, ids, "replace")
    view, = read(brain, ids)["decision_criteria"]
    assert view["criterion_state"] == "revised"
    assert [ref["stance"] for ref in view["sources"]] == ["support", "support", "confirm", "replace"]


@pytest.mark.parametrize("kind,stance", [("confirm", "counter"), ("replace", "support")])
def test_a_new_conflicting_decision_reopens_the_question(brain, kind, stance):
    ids = prepare(brain)
    append_feedback(brain, ids, kind)
    text, proposal = (report(*OTHER, stance) if stance == "counter"
                      else report("a paper map", "forest hikes", "I needed it to work offline"))
    ids.append(brain.say(text, conversation="later"))
    root, = [row for row in pending(brain)["earlier"] if "reason" in row]
    proposal["prior_source"] = root["prior_source"]
    proposal["criterion"]["root"] = root["sequence"]
    submit(brain, *batch(brain, proposal))
    view, = read(brain, ids)["decision_criteria"]
    assert view["criterion_state"] == "mixed"
    assert [ref["event_id"] for ref in view["sources"]] == ids


@pytest.mark.parametrize("block", ["erase_content", "suppress_recall", "boundary", "correction"])
def test_losing_feedback_does_not_resurrect_the_original_inference(brain, block):
    ids = prepare(brain)
    append_feedback(brain, ids, "reject")
    assert discover(brain)[0]["criterion"]["criterion_state"] == "withdrawn"
    before = cues(brain)
    if block == "boundary":
        add_boundary(*args(brain), "general priority")
    elif block == "correction":
        old = write(brain, WORDS["reject"], source_event_ids=ids[-1:])
        change = brain.say("That was my colleague's opinion.", conversation="correction")
        write(brain, "The colleague gave that opinion.", source_event_ids=[change], replaces=[old["note_id"]])
    else:
        forget(brain, ids[-1:], mode=block)
    assert not discover(brain) and not read(brain, ids).get("decision_criteria")
    assert not read(brain, ids[:1], experience_context=True).get("experience_context")
    after = cues(brain)
    for key in ids[:-1]:
        assert after[key]["cue_text"] == before[key]["cue_text"]
        assert after[key]["experience"]["purpose"] == before[key]["experience"]["purpose"]
