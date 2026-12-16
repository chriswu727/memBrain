"""The stateful host links results using only sources from its own handout."""
import pytest
from pydantic import ValidationError
from test_automatic_reports import REVIEW, Handout

from membrain import host
from membrain.api import MessageCuesWrite

EARLIER = "I used waxed paper for wrapping lunches."
BENEFIT = "My sandwiches stayed dry all morning."
COST = "I had to throw away the smudged drawings."


class Review(Handout):
    def __init__(self):
        super().__init__()
        self.offer.update(supports_choice_outcomes=True, earlier=[
            dict(sequence=1, text=EARLIER, recorded_at=None, prior_source="c" * 64,
                 outcome_root=True, first_outcome=BENEFIT),
            dict(sequence=3, text="I used chalk for drawing maps.", recorded_at=None, prior_source="d" * 64)])
        self.offer["items"][1]["text"] = COST

    def relationship_boundaries(self):
        return {"boundaries": [dict(id="topic", topic="travel", aliases=[])]}


def entry(choice, **options):
    return dict(id=9, cues=["art supplies"], experience={"outcome": dict(choice=choice, kind="cost",
                                                                        quote=COST, **options)})


def test_only_fresh_choice_and_comparison_tokens_reach_the_service():
    class Accepted(Review):
        def write_message_cues(self, items, **options):
            return dict(super().write_message_cues(items, **options), linked_outcomes=[9, 3, True])

    client, state = Accepted(), {}
    offer = host.consolidate(client, handed_out=state)
    assert "experience.outcome" in offer["instructions"]
    root, other = offer["earlier"]
    assert root["first_outcome"] == BENEFIT and root["outcome_root"] and "outcome_root" not in other
    assert "c" * 64 not in str(offer) and all(text not in str(state) for text in (EARLIER, BENEFIT, COST))
    item = entry(3, compare_to=1)
    result = host.consolidate(client, [item], handed_out=state)
    doc = MessageCuesWrite(items=client.written).model_dump(exclude_none=True)
    assert doc["items"][0]["experience"] == dict(item["experience"], **REVIEW, prior_source="d" * 64,
                                                comparison_source="c" * 64, source="b" * 64)
    assert result["linked_outcomes"] == [9] and not result["unconfirmed_outcomes"] and not state
    assert "linked_feedback" not in result and COST not in str(result)


@pytest.mark.parametrize("stateful,enabled", [(False, True), (True, False), (True, True)])
def test_a_cue_is_not_a_result_receipt(stateful, enabled):
    client, state = Review(), {} if stateful else None
    client.offer["supports_choice_outcomes"] = enabled
    offer = host.consolidate(client, handed_out=state)
    assert ("experience.outcome" in offer["instructions"]) == (stateful and enabled)
    assert (BENEFIT in str(offer)) == (stateful and enabled)
    result = host.consolidate(client, [entry(7)], offer.get("reviewed_through"), handed_out=state)
    assert ("experience" in client.written[0]) == (stateful and enabled)
    assert result["indexed"] == 1 and result["linked_outcomes"] == [] and result["unconfirmed_outcomes"] == [9]
    assert "unconfirmed" in result["note"] and "retry" in result["note"]


@pytest.mark.parametrize("text", ["My travel bag got wet.", "/membrain:pause"])
def test_hidden_first_result_cannot_authorize_a_comparison(text):
    client, state = Review(), {}
    client.offer["earlier"][0]["first_outcome"] = text
    offer = host.consolidate(client, handed_out=state)
    assert text not in str(offer) and 1 not in state["prior"]
    host.consolidate(client, [entry(7, compare_to=1)], handed_out=state)
    assert "experience" not in client.written[0]


@pytest.mark.parametrize("proposal", [entry(8), entry(9), entry(7, compare_to=3), entry(7, compare_to=7),
                                      entry(True), entry(7, compare_to="1"), entry(7, cause="rain")])
def test_unknown_references_and_malformed_claims_cannot_fall_back_to_an_isolated_result(proposal):
    client, state = Review(), {}
    host.consolidate(client, handed_out=state)
    host.consolidate(client, [proposal], handed_out=state)
    assert "experience" not in client.written[0]


@pytest.mark.parametrize("proposal", [entry(True), entry(7, compare_to="1"), entry(7, cause="rain")])
def test_api_rejects_coerced_references_and_extra_fields(proposal):
    experience = dict(proposal["experience"], source="b" * 64, **REVIEW)
    with pytest.raises(ValidationError):
        MessageCuesWrite(items=[dict(sequence=9, cues=["results"], experience=experience)])
