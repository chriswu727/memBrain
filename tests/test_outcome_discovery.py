"""The review must surface past consequences before the host can judge a new analogy."""
from contextlib import suppress

import pytest
from test_choice_outcomes import (
    BAGS,
    FIRST,
    FRUIT,
    HERBS,
    SECOND,
    TRAYS,
    choice,
    first_pair,
    outcome,
)
from test_compact_return import RankedHits
from test_decision_discovery import discover
from test_experience_index import args, index, submit
from test_memory_consolidation import _call
from test_note_lineage import forget
from test_prior_experiences import pending
from test_review_discovery import distractors
from test_timeline import brain as brain

from membrain import desktop, embedded_database, host, workspace
from membrain.mcp_server import create_server
from membrain.relationship import add_boundary

pytestmark = pytest.mark.integration

LATER = "I saw bruising on half the apples after the journey."


def followup(brain):
    ids = first_pair(brain)
    ids.append(brain.say(FRUIT["cost"], conversation="update"))
    offer = pending(brain)
    submit(brain, [outcome(offer, offer["items"][0], offer["earlier"][0], "cost")], offer["through_sequence"])
    assert discover(brain)[0]["criterion"]["criterion_state"] == "mixed_outcomes"
    return ids


def clutter(brain):
    distractors(brain, ["measuring angles", "art class", "navigation", "calligraphy", "stencils"])


@pytest.mark.parametrize("supplement", [True, False])
def test_choice_precedes_results_across_timestamp_precision_changes(brain, monkeypatch, supplement):
    ids = followup(brain)
    client = RankedHits(brain, monkeypatch)

    def timeline(**kwargs):
        page = brain.timeline(**kwargs)
        # The clock serializes exact seconds without a fractional part.
        for item in [*page["items"], *page.get("experience_context", {}).get("originals", [])]:
            suffix = ("", ".020", ".030")[ids.index(item["event_id"])]
            item["recorded_at"] = f"2026-06-01T12:00:00{suffix}Z"
        return page

    client.timeline = timeline
    result = client.context(ids[-1:] if supplement else ids[::-1])
    assert client.traces[-1] == ids
    assert result.index(FIRST) < result.index(FRUIT["benefit"]) < result.index(FRUIT["cost"])
    assert "cost after E1" in result


def test_later_consequences_retrieve_the_original_and_both_sides(brain):
    followup(brain)
    clutter(brain)
    brain.say(LATER, conversation="new")
    old = pending(brain)["earlier"]
    assert len(old) == 4 and old[0]["text"] == FIRST
    assert FRUIT["benefit"] in str(old[0]) and FRUIT["cost"] in str(old[0])


def test_room_for_only_the_initial_benefit_does_not_hide_the_later_cost(brain):
    followup(brain)
    text = "I am sorting fruit for the next delivery and arranging the packing materials for the morning."
    brain.say(text, conversation="new")
    old = pending(brain)["earlier"]
    assert len(old) == 1 and FRUIT["cost"] in str(old)
    assert not pending(brain, max_characters=200).get("earlier")


def test_an_effect_cue_can_bridge_languages_without_becoming_evidence(brain):
    brain.say(FIRST)
    brain.say(FRUIT["cost"])
    page = pending(brain)
    a, b = page["items"]
    observation = outcome(page, b, a, "cost")
    observation["cues"] = ["运输碰伤 隐形索引"]
    submit(brain, [choice(page, a, BAGS), observation], page["through_sequence"])
    clutter(brain)
    brain.say("那批货运输碰伤了好多。", conversation="other")
    offer = pending(brain)
    assert offer["earlier"][0]["text"] == FIRST
    assert "隐形索引" not in str(offer)
    submit(brain, [dict(sequence=offer["items"][0]["sequence"], cues=["transport damage"])],
           offer["through_sequence"])
    view = discover(brain)[0]["criterion"]
    assert len(view["sources"]) == 2 and view["criterion_state"] == "observed_cost"


def test_the_original_conversation_survives_distractors_but_does_not_create_a_link(brain):
    brain.say(FIRST, conversation="fruit")
    index(brain, BAGS)
    clutter(brain)
    brain.say("回来才发现全都烂了。", conversation="fruit")
    offer = pending(brain)
    old = offer["earlier"][0]
    assert old["text"] == FIRST and old["same_session_as"] == offer["items"][0]["sequence"]
    assert not discover(brain)


def pair(brain):
    ids = [brain.say(t, conversation=f"step-{i}") for i, t in enumerate(
        [FIRST, SECOND, FRUIT["benefit"], HERBS["cost"]])]
    page = pending(brain)
    a, b, c, d = page["items"]
    entries = [choice(page, a, BAGS), choice(page, b, TRAYS),
               outcome(page, c, a, "benefit"), outcome(page, d, b, "cost", a)]
    submit(brain, entries, page["through_sequence"])
    return ids


@pytest.mark.parametrize("hide", ["erase", "boundary", "short", "none"])
def test_compared_outcomes_are_indivisible_and_keep_their_actual_target(brain, hide):
    ids = pair(brain)
    clutter(brain)
    text = "My next shipment was ruined by mildew in the cabin during the crossing."
    brain.say(text, conversation="ferry")
    page = pending(brain)
    first, second = page["earlier"][:2]
    assert first["text"] == FIRST and second["text"] == SECOND
    assert first["first_outcome"] == FRUIT["benefit"]
    assert first["later_outcomes"] == [{"choice": second["sequence"], "text": HERBS["cost"]}]
    if hide == "none":
        return
    if hide == "erase":
        forget(brain, ids[-1:])
    if hide == "boundary":
        add_boundary(*args(brain), "mildew")
    offer = pending(brain, max_characters=200 if hide == "short" else 6000)
    assert FRUIT["benefit"] not in str(offer) and HERBS["cost"] not in str(offer)
    assert all(not r.get("outcome_root") for r in offer.get("earlier", []))


@pytest.mark.parametrize("hidden", [SECOND, HERBS["cost"], FIRST, FRUIT["benefit"]])
def test_host_drops_the_whole_comparison_if_a_source_becomes_unavailable(hidden):
    original = dict(sequence=1, text=FIRST, first_outcome=FRUIT["benefit"],
                    later_outcomes=[dict(choice=2, text=HERBS["cost"])])
    unrelated = dict(sequence=9, text="I used a pencil for sketches.")
    visible = host._visible_prior([original, dict(sequence=2, text=SECOND), unrelated], lambda text: text != hidden)
    assert visible == [unrelated]


@pytest.mark.skipif(not embedded_database.available(), reason="embedded PostgreSQL required")
def test_installed_review_matches_effects_before_the_host_submits_a_comparison(tmp_path, monkeypatch):
    directory = tmp_path / "brain"
    project = workspace.label(str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MEMBRAIN_SEMANTIC", "0")
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            def collect(rows):
                for session, text, turn in rows:
                    host.prompt_context(directory, session, text, turn_id=turn, workspace=project)
                    host.finish_turn(directory, session, "OK.", turn_id=turn, workspace=project)
                server = create_server(client, directory=directory)
                return server, _call(server, "memory_consolidate", {})

            def save(server, page, annotations):
                entries = [dict(id=m["id"], cues=["harvest"], experience=e)
                           for m, e in zip(page["messages"], annotations, strict=True)]
                return _call(server, "memory_consolidate", {"cues": entries})

            server, page = collect([("bag", t, str(n)) for n, t in enumerate([FIRST, FRUIT["benefit"], FRUIT["cost"]])])
            root = page["messages"][0]["id"]
            save(server, page, [BAGS] + [dict(outcome=dict(choice=root, kind=k, quote=FRUIT[k]))
                                         for k in ("benefit", "cost")])
            tasks = ["map drawing", "translations", "block printing", "navigation", "sculpture"]
            server, page = collect([("returning-session", SECOND, "1")] + [
                (task, f"I used paper for {task}.", "1") for task in tasks])
            save(server, page, [TRAYS] + [dict(purpose=t, action="used", value="paper", mode="use") for t in tasks])
            result = "I lost half my mint to bruising in the trays."
            server, page = collect([("returning-session", result, "2")])
            old = {r["text"]: r for r in page["earlier"]}
            assert old[FIRST]["later_outcomes"] == [dict(choice=root, text=FRUIT["cost"])]
            assert old[SECOND]["session"] == page["messages"][0]["session"]
            assert "returning-session" not in str(page)
            saved = save(server, page, [dict(outcome=dict(choice=old[SECOND]["id"], kind="cost",
                                                          quote=result, compare_to=root))])
            assert saved["linked_outcomes"] == [page["messages"][0]["id"]]
            context = _call(server, "memory_decisions", {})["context"]
            assert all(t in context for t in (FIRST, SECOND, *FRUIT.values(), result))
    finally:
        with suppress(desktop.DesktopError):
            desktop.stop(directory)
