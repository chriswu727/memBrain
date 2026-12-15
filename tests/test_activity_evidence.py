"""Older clients and stored interpretations never acquire host review by implication."""
import pytest
from test_automatic_reports import Handout, automatic_batch
from test_experience_index import FIRST, SECOND, USE, batch, histories, submit
from test_timeline import brain as brain

from membrain import host


def test_host_exposes_only_the_original_and_keeps_only_its_token_between_calls():
    client, state = Handout(), {}
    text = "I made life studies in charcoal."
    client.offer["anchors"] = [dict(sequence=2, text=text, recorded_at="2026-10-05T09:00:00Z", prior_source="f" * 64)]
    offer = host.consolidate(client, handed_out=state)
    assert offer["anchors"][0]["text"] == text and "prior_source" not in str(offer)
    assert text not in str(state) and "anchors" in offer["instructions"]
    assert "error" in host.consolidate(client, [{"id": 2, "cues": ["replace"]}], handed_out=state)
    entries = [dict(id=k, cues=["studio supplies"], experience=dict(USE, same_purpose_as=2)) for k in (7, 9)]
    host.consolidate(client, entries, handed_out=state)
    assert not state and len(client.written) == 2
    for item in client.written:
        assert item["experience"]["same_purpose_as"] == 2
        assert item["experience"]["prior_source"] == "f" * 64


@pytest.mark.parametrize("extra", [[], [11], [True], [0]])
def test_host_series_ids_must_come_from_the_same_handout(extra):
    client, state = Handout(), {}
    client.offer["supports_series"] = True
    rows = client.offer["items"]
    rows.insert(1, {**rows[0], "sequence": 8})
    for i, row in enumerate(rows):
        row["conversation_id"] = f"private-{i // 2}"
    offer = host.consolidate(client, handed_out=state)
    assert "same_task" in offer["instructions"]
    assert "private-" not in str((offer, state))
    assert [m["session"] for m in offer["messages"]] == [1, 1, 2]
    entries = [dict(id=k, cues=["art supplies"], experience=USE.copy()) for k in (7, 8, 9)]
    entries[0]["experience"]["same_task"] = [8, 9, *extra]
    host.consolidate(client, entries, handed_out=state)
    assert client.written[0]["experience"]["same_task"] == ([7, 8, 9] if extra else [8, 9])


def test_an_older_service_never_receives_the_new_series_field():
    client, state = Handout(), {}
    client.offer["items"].insert(1, {**client.offer["items"][0], "sequence": 8})
    offer = host.consolidate(client, handed_out=state)
    assert "same_task" not in offer["instructions"]
    entries = [dict(id=k, cues=["art supplies"], experience=USE.copy()) for k in (7, 8, 9)]
    entries[0]["experience"]["same_task"] = [8, 9]
    host.consolidate(client, entries, handed_out=state)
    assert "same_task" not in client.written[0]["experience"]


@pytest.mark.parametrize("stateful", [True, False])
def test_only_a_current_stateful_handout_can_forward_a_link(stateful):
    client, state = Handout(), {} if stateful else None
    client.offer["items"][1]["text"] = "I used charcoal for life drawing."
    offer = host.consolidate(client, handed_out=state)
    assert ("same_purpose_as" in offer["instructions"]) is stateful
    proposal = {**USE, "purpose": "life drawing", "same_purpose_as": 7}
    cues = [{"id": 7, "cues": ["art tools"], "experience": USE},
            {"id": 9, "cues": ["art tools"], "experience": proposal}]
    host.consolidate(client, cues, offer.get("reviewed_through"), handed_out=state)
    first, second = client.written
    if stateful:
        assert second["experience"]["same_purpose_as"] == first["sequence"]
        assert state == {}
    else:
        assert "experience" not in first and "experience" not in second


@pytest.mark.integration
def test_old_semantic_requests_can_only_supply_literal_evidence(brain):
    literal = brain.say(FIRST)
    other = brain.say("At art school I used charcoal for figure drawing.", conversation="second")
    items, end = automatic_batch(brain)
    for item in items:
        item["experience"]["semantic"] = True
    result = submit(brain, items, end)
    assert (result["written"], result["experiences_indexed"]) == (2, 1)
    assert not histories(brain, [literal, other])
    assert len(brain.timeline(event_ids=[literal, other])["items"]) == 2


@pytest.mark.integration
@pytest.mark.parametrize("versions", [(2, 3), (2, 1), (1, 3)])
def test_legacy_offsets_survive_without_supplying_a_vote_or_being_upgraded(brain, versions):
    ids = [brain.say(FIRST), brain.say(SECOND, conversation="second")]
    items, end = batch(brain, USE, USE)
    assert submit(brain, items, end)["experiences_indexed"] == 2
    assert histories(brain, ids)[0]["state"] == "pattern"
    # Simulate older installations. Even if the offsets would pass the current
    # literal reader, they were produced by a different reader, without review.
    with brain.service.database.transaction(brain.principal) as conn:
        for event, version in zip(ids, versions, strict=True):
            if version != 1:
                conn.execute("UPDATE memory_message_cues SET experience=experience || "
                             "jsonb_build_object('version',%s::int,'automatic',true) "
                             "WHERE brain_id=%s AND event_id=%s", (version, brain.brain, event))
    assert submit(brain, items, end)["experiences_indexed"] == 0
    page = brain.timeline(event_ids=ids, experiences=True)
    assert "experience_histories" not in page and "experience_comparisons" not in page
    assert [item["text"] for item in page["items"]] == [SECOND, FIRST]
    with brain.service.database.transaction(brain.principal) as conn:
        rows = conn.execute("SELECT event_id,experience FROM memory_message_cues WHERE brain_id=%s",
                            (brain.brain,)).fetchall()
    assert {r["event_id"]: r["experience"]["version"] for r in rows} == dict(zip(ids, versions, strict=True))
