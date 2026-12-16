"""Read results from stateful MCP, ordinary recall and later review handouts."""
from contextlib import suppress

import pytest
from test_choice_outcomes import BAGS, FIRST, FRUIT, HERBS, SECOND, TRAYS, first_pair, outcome
from test_compact_return import RankedHits
from test_decision_context import Client
from test_decision_criteria import read
from test_decision_discovery import discover
from test_experience_index import index, submit
from test_memory_consolidation import _call
from test_prior_experiences import pending
from test_timeline import brain as brain

from membrain import decision_context, desktop, embedded_database, host, plugin, workspace
from membrain.mcp_server import create_server


@pytest.mark.integration
def test_result_after_review_in_the_original_session_is_not_a_second_vote(brain, monkeypatch):
    before = brain.say(FIRST)
    index(brain, BAGS)
    after = brain.say(FRUIT["benefit"])
    offer = pending(brain)
    target, = offer["earlier"]
    entry = outcome(offer, offer["items"][0], target, "benefit")
    submit(brain, [entry], offer["through_sequence"])
    view, = read(brain, [before, after])["decision_criteria"]
    assert view["criterion_state"] == "observed_benefit"
    client = RankedHits(brain, monkeypatch)
    for hit in (before, after):
        text = client.context([hit])
        assert FIRST in text and FRUIT["benefit"] in text
        assert "benefit after E" in text and "No cause" in text
        assert client.traces[-1] == [before, after]


@pytest.mark.integration
@pytest.mark.parametrize("bad", ["choice", "stance", "root", "link", "missing", "budget"])
def test_broken_result_never_generates_an_uncited_hypothesis(brain, bad):
    first_pair(brain)
    client = Client(discover(brain))
    context = decision_context.for_host(client, None)["context"]
    assert "A reported benefit" in context
    example = client.examples[0]
    ref = example["criterion"]["sources"][-1]
    if bad == "missing":
        example["originals"].pop()
    elif bad != "budget":
        ref[{"root": "outcome_root"}.get(bad, bad)] = {"choice": 99, "stance": "cost", "root": True, "link": "x"}[bad]
    result = decision_context.for_host(client, None, limit=len(context) - (bad == "budget"))
    assert "No complete" in result["context"] and client.trace == []


@pytest.mark.skipif(not embedded_database.available(), reason="embedded PostgreSQL required")
def test_two_old_choices_can_receive_their_first_results_together(tmp_path, monkeypatch):
    directory = tmp_path / "brain"
    project = workspace.label(str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MEMBRAIN_SEMANTIC", "0")
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            for stage, texts in enumerate(((FIRST, SECOND), (FRUIT["benefit"], HERBS["cost"]))):
                for n, text in enumerate(texts):
                    session = f"stage-{stage}-{n}"
                    host.prompt_context(directory, session, text, turn_id="turn", workspace=project)
                    host.finish_turn(directory, session, "OK.", turn_id="turn", workspace=project)
                server = create_server(client, directory=directory)
                offer = _call(server, "memory_consolidate", {})
                assert "experience.outcome" in offer["instructions"]
                if stage:
                    choices = {r["text"]: r["id"] for r in offer["earlier"]}
                    assert not any(r.get("first_outcome") for r in offer["earlier"])
                    fields = [{"outcome": dict(choice=choices[FIRST], kind="benefit", quote=texts[0])},
                              {"outcome": dict(choice=choices[SECOND], compare_to=choices[FIRST],
                                               kind="cost", quote=texts[1])}]
                else:
                    fields = [BAGS, TRAYS]
                entries = [dict(id=m["id"], cues=["food storage"], experience=f)
                           for m, f in zip(offer["messages"], fields, strict=True)]
                saved = _call(server, "memory_consolidate", {"cues": entries[::-1]})
                assert saved["experiences_indexed"] == 2
            assert saved["linked_outcomes"] == [entry["id"] for entry in entries]
            text = _call(server, "memory_decisions", {})["context"]
            assert "Both benefits and downsides" in text and "No cause" in text
            assert "benefit after choice 1" in text and "cost after choice 2" in text
            opening = plugin.session_start({"session_id": "new", "cwd": str(tmp_path)}, directory)
            assert "both benefits and downsides" in opening and HERBS["cost"] in opening
    finally:
        with suppress(desktop.DesktopError):
            desktop.stop(directory)
