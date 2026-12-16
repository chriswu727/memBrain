"""Later consequences are evidence about choices, never an extra report of use."""
import pytest
from test_decision_context import Client
from test_decision_criteria import read
from test_decision_discovery import discover
from test_experience_index import args, index, observe, submit
from test_note_lineage import forget, write
from test_prior_experiences import cues, pending
from test_timeline import brain as brain

from membrain import decision_context
from membrain.relationship import add_boundary

pytestmark = pytest.mark.integration

FIRST = "I used mesh bags for packing produce."
SECOND = "I switched to slotted trays for drying herbs."
BAGS = dict(value="mesh bags", action="used", purpose="packing produce", mode="use")
TRAYS = dict(value="slotted trays", action="switched to", purpose="drying herbs", mode="switch")
FRUIT = {"benefit": "I found every peach intact after the trip.",
         "cost": "I lost half my peaches to bruising on the trip."}
HERBS = {"benefit": "I saved the entire mint harvest.", "cost": "I lost most of my mint to mildew."}


def choice(offer, row, fields):
    return dict(sequence=row["sequence"], cues=["food storage"], experience={**offer["experience_review"], **fields})


def outcome(offer, row, target, kind, compare=None):
    assert offer["supports_choice_outcomes"] is True
    claim = dict(choice=target["sequence"], quote=row["text"], kind=kind)
    proposal = dict(offer["experience_review"], source=row["experience_source"], outcome=claim)
    if "prior_source" in target:
        proposal["prior_source"] = target["prior_source"]
    if compare:
        claim["compare_to"] = compare["sequence"]
        if "prior_source" in compare:
            proposal["comparison_source"] = compare["prior_source"]
    return dict(sequence=row["sequence"], cues=["food waste"], experience=proposal)


def first_pair(brain, kind="benefit"):
    ids = [brain.say(FIRST), brain.say(FRUIT[kind])]
    offer = pending(brain)
    a, b = offer["items"]
    items = [choice(offer, a, BAGS), outcome(offer, b, a, kind)]
    assert submit(brain, items, offer["through_sequence"])["linked_outcomes"] == [b["sequence"]]
    view, = read(brain, ids)["decision_criteria"]
    assert view["criterion_state"] == "observed_" + kind
    assert FRUIT[kind] not in str(cues(brain)[ids[1]]["experience"])
    return ids


@pytest.mark.parametrize("left,right,state", [("benefit", "benefit", "repeated_benefit"),
                                              ("cost", "cost", "repeated_cost"),
                                              ("benefit", "cost", "mixed_outcomes")])
def test_interleaved_outcomes_use_the_cited_choice_and_keep_all_sources(brain, left, right, state):
    texts = [FIRST, SECOND, FRUIT[left], HERBS[right]]
    ids = [brain.say(text, conversation=f"day-{i}") for i, text in enumerate(texts)]
    offer = pending(brain)
    a, b, c, d = offer["items"]
    items = [choice(offer, a, BAGS), choice(offer, b, TRAYS),
             outcome(offer, c, a, left), outcome(offer, d, b, right, a)]
    saved = submit(brain, items[::-1], offer["through_sequence"])
    assert saved["linked_outcomes"] == [c["sequence"], d["sequence"]]
    view, = read(brain, ids[::-1])["decision_criteria"]
    assert view["criterion_state"] == state and [s["event_id"] for s in view["sources"]] == ids
    assert [s["mode"] for s in view["sources"]] == ["use", "switch", "outcome", "outcome"]
    assert all("reason" not in ref for ref in view["sources"][:2])
    assert [(s["choice"], s["stance"]) for s in view["sources"][2:]] == [
        (a["sequence"], left), (b["sequence"], right)]
    assert not read(brain, ids[:-1]).get("decision_criteria")
    for hit in ids:
        context = read(brain, [hit], experience_context=True)["experience_context"]
        assert context["criterion"] == view
        assert {item["event_id"] for item in context["originals"]} == set(ids) - {hit}
    client = Client(discover(brain))
    rendered = decision_context.for_host(client, None)["context"]
    assert client.trace == ids and all(text in rendered for text in texts)
    client.examples[0]["originals"].pop()
    assert "No complete" in decision_context.for_host(client, None)["context"] and client.trace == []


@pytest.mark.parametrize("tamper", [None, "prior_source", "comparison_source"])
def test_comparing_two_previous_choices_requires_both_fresh_links(brain, tamper):
    ids = first_pair(brain, "cost")
    ids.append(brain.say(SECOND, conversation="garden"))
    index(brain, TRAYS)
    ids.append(brain.say(HERBS["benefit"], conversation="later"))
    offer = pending(brain)
    earlier = {row["text"]: row for row in offer["earlier"]}
    item = outcome(offer, offer["items"][0], earlier[SECOND], "benefit", earlier[FIRST])
    if tamper:
        item["experience"][tamper] = "0" * 64
    saved = submit(brain, [item], offer["through_sequence"])
    example, = discover(brain)
    if tamper:
        assert saved["linked_outcomes"] == [] and not cues(brain)[ids[-1]]["experience"]
        assert example["criterion"]["criterion_state"] == "observed_cost"
    else:
        assert saved["linked_outcomes"] == [item["sequence"]]
        assert example["criterion"]["criterion_state"] == "mixed_outcomes"
        assert [s["event_id"] for s in example["criterion"]["sources"]] == ids


@pytest.mark.parametrize("fault", ["actor", "workspace", "source", "stale", "quote", "self", "question", "automatic"])
def test_unverified_outcome_only_saves_a_cue(brain, fault):
    brain.say(FIRST)
    scope = {"actor": {"actor_ref": "other"}, "workspace": {"workspace_ref": "other"}}.get(fault, {})
    new = observe(brain, "Did I lose any peaches?" if fault == "question" else FRUIT["cost"], "trip", **scope)
    offer = pending(brain)
    a, b = offer["items"]
    first, second = choice(offer, a, BAGS), outcome(offer, b, a, "cost")
    proposal = second["experience"]
    if fault == "source":
        proposal["source"] = "0" * 64
    elif fault == "stale":
        proposal["recording_revision"] += 1
    elif fault == "quote":
        proposal["outcome"]["quote"] = "half my peaches"
    elif fault == "self":
        proposal["outcome"]["choice"] = b["sequence"]
    elif fault == "automatic":
        first["experience"] = dict(offer["experience_review"], source=a["experience_source"])
    saved = submit(brain, [first, second], offer["through_sequence"])
    assert saved["written"] == 2 and saved["linked_outcomes"] == []
    assert not cues(brain)[new]["experience"] and not discover(brain)


@pytest.mark.parametrize("block", ["erase_choice", "erase_content", "suppress_recall", "boundary", "correction"])
def test_one_choice_cannot_vote_twice_or_regain_a_benefit_by_losing_a_cost(brain, block):
    ids = first_pair(brain)
    for kind, text in [("benefit", "My fruit arrived intact again."), ("cost", FRUIT["cost"])]:
        ids.append(brain.say(text, conversation=f"next-{kind}"))
        offer = pending(brain)
        target, = [row for row in offer["earlier"] if row["text"] == FIRST]
        item = outcome(offer, offer["items"][0], target, kind)
        assert submit(brain, [item], offer["through_sequence"])["linked_outcomes"] == [item["sequence"]]
        view, = read(brain, ids)["decision_criteria"]
        assert view["criterion_state"] == ("mixed_outcomes" if kind == "cost" else "observed_benefit")
    if block == "boundary":
        add_boundary(*args(brain), "bruising")
    elif block == "correction":
        old = write(brain, FRUIT["cost"], source_event_ids=ids[-1:])
        new = brain.say("The damage happened in a different crate.", conversation="correction")
        write(brain, "The other crate was damaged.", source_event_ids=[new], replaces=[old["note_id"]])
    elif block == "erase_choice":
        forget(brain, ids[:1])
    else:
        forget(brain, ids[-1:], mode=block)
    assert not discover(brain) and not read(brain, ids).get("decision_criteria")
    assert not read(brain, ids[1:2], experience_context=True).get("experience_context")
