"""Exercise a live memory decision twice without giving the caller control over source scope."""
from contextlib import suppress
from copy import deepcopy

import pytest
from pydantic import ValidationError
from test_conditional_outcomes import add
from test_decision_context import Client
from test_decision_discovery import discover
from test_memory_consolidation import _call
from test_timeline import brain as brain

from membrain import decision_context, desktop, embedded_database, host, workspace
from membrain.decision_check import DecisionCheck
from membrain.mcp_server import create_server

pytestmark = pytest.mark.integration


def server_for(brain, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    client = Client(discover(brain))
    for example in client.examples:
        for item in example["originals"]:
            item["workspaces"] = [workspace.label(str(tmp_path))]
    return client, create_server(client, directory=tmp_path)


def read(server, **kwargs):
    return _call(server, "memory_decisions", kwargs)


def test_existing_matches_and_new_conditions_require_different_actions(brain, tmp_path, monkeypatch):
    home = add(brain, 0)
    add(brain, 1, same=home)
    add(brain, 2)
    client, server = server_for(brain, tmp_path, monkeypatch)
    initial = read(server)
    stable, limited = initial["checks"]
    assert (stable["setting"], stable["confidence"], stable["direction"]) == ("S1", "supported", "benefit")
    assert limited["setting"] == "S2" and limited["confidence"] == "limited"
    request = dict(ref=stable["ref"], fit="match", stakes="routine")
    result = read(server, check=request)
    assert result["action"] == "use_history" and result["direction"] == "benefit"
    assert "context" not in result and len(client.trace) == 6
    for changes in (dict(fit="unknown"), dict(fit="changed"), dict(ref=limited["ref"])):
        result = read(server, check={**request, **changes})
        assert result["action"] == "verify" and "direction" not in result
    assert read(server, check=dict(request, stakes="consequential"))["action"] == "reassess"


def observation(*pairs, goal="minimize", margin=0):
    return dict(goal=goal, margin=margin, pairs=[dict(trial=n, baseline=a, option=b)
                                               for n, (a, b) in enumerate(pairs, 1)])


def test_measurements_can_contradict_a_matching_setting_without_rewriting_it(brain, tmp_path, monkeypatch):
    home = add(brain, 0)
    add(brain, 1, same=home)
    client, server = server_for(brain, tmp_path, monkeypatch)
    before = deepcopy(client.examples)
    page = read(server)
    request = dict(ref=page["checks"][0]["ref"], fit="match", stakes="routine")
    trials = observation((80, 100), (90, 150))
    result = read(server, check=dict(request, observation=trials))
    assert result["contradicts_history"] and result["direction"] == "cost"
    assert result["action"] == "use_current" and result["reason"] == "contrary_measurements"
    assert "150" not in str(result)
    higher = read(server, check=dict(request, observation=dict(trials, goal="maximize")))
    assert higher["direction"] == "benefit" and "contradicts_history" not in higher
    critical = read(server, check=dict(request, observation=trials, stakes="consequential"))
    assert critical["action"] == "reassess" and "direction" not in critical
    assert client.examples == before and page == read(server)


def test_measured_shift_overrides_match_and_rejects_unrepresentative_trials(brain, tmp_path, monkeypatch):
    home = add(brain, 0)
    add(brain, 1, same=home)
    _, server = server_for(brain, tmp_path, monkeypatch)
    check = dict(ref=read(server)["checks"][0]["ref"], fit="match", stakes="routine")
    env = dict(previous=[0.1, 0.3], current=0.4, tolerance=0.3)
    assert read(server, check=dict(check, environment=env))["action"] == "use_history"
    for fit in ("changed", "unknown"):
        assert read(server, check=dict(check, fit=fit, environment=env))["action"] == "verify"
    env["current"] = 0.5
    shifted = read(server, check=dict(check, environment=env))
    assert shifted["environment_shift"] and shifted["fit"] == "changed"
    assert shifted["action"] == "verify" and "direction" not in shifted
    trials = observation((10, 20), (10, 30))
    req = dict(check, environment=env, observation=trials)
    trials["pairs"][0]["condition"] = 0.4
    for other in (None, 0.1):
        trials["pairs"][1]["condition"] = other
        response = read(server, check=req)
        assert response["reason"] == "unrepresentative_comparison" and "direction" not in response
    trials["pairs"][1]["condition"] = 0.7
    assert read(server, check=dict(check, observation=trials))["reason"] == "missing_environment"
    result = read(server, check=req)
    assert result["action"] == "use_current" and result["direction"] == "cost"
    assert result["environment_shift"] and result["contradicts_history"]
    for change in (dict(previous=[]), dict(previous=[0]*13), dict(current=float("nan")), dict(tolerance=-1)):
        with pytest.raises(ValidationError):
            DecisionCheck.model_validate(dict(check, environment={**env, **change}))


def test_no_choice_from_ties_outliers_duplicates_or_a_single_trial(brain, tmp_path, monkeypatch):
    add(brain, 0)
    _, server = server_for(brain, tmp_path, monkeypatch)
    request = dict(ref=read(server)["checks"][0]["ref"], fit="unknown", stakes="routine")
    duplicate = observation((5, 2), (5, 2))
    duplicate["pairs"][1]["trial"] = 1
    for trials in (observation((9, 12)), observation((0.1, 0.4), (0.2, 0.8), margin=0.3),
                   observation((4, 4), (1, 2)), observation((1, 2), (10000, 3), (1, 2)), duplicate):
        response = read(server, check=dict(request, observation=trials))
        assert response["action"] == "reassess" and "direction" not in response


def test_suspended_and_recovered_settings_both_need_current_evidence(brain, tmp_path, monkeypatch):
    home = add(brain, 4, compare=False)
    add(brain, 0, same=home)
    _, server = server_for(brain, tmp_path, monkeypatch)
    disputed = read(server)["checks"][0]
    assert disputed["basis"] == "conflict" and "direction" not in disputed
    add(brain, 1, same=home)
    add(brain, 5, same=home)
    _, server = server_for(brain, tmp_path, monkeypatch)
    recovered = read(server)["checks"][0]
    assert recovered["confidence"] == "tentative" and recovered["direction"] == "benefit"
    request = dict(ref=recovered["ref"], fit="match", stakes="routine")
    assert read(server, check=request)["action"] == "verify"
    result = read(server, check=dict(request, observation=observation((3, 6), (4, 5))))
    assert result["direction"] == "cost" and result["contradicts_history"]


@pytest.mark.parametrize("change", ["connection", "removed", "boundary", "modified", "new_actor"])
def test_a_reference_cannot_follow_a_changed_or_hidden_example(brain, tmp_path, monkeypatch, change):
    home = add(brain, 0)
    add(brain, 1, same=home)
    client, server = server_for(brain, tmp_path, monkeypatch)
    request = dict(ref=read(server)["checks"][0]["ref"], fit="match", stakes="routine")
    if change == "connection":
        server = create_server(client, directory=tmp_path)
    elif change == "removed":
        client.examples[0]["originals"].pop()
    elif change == "boundary":
        client.boundaries = [{"topic": "cloth cover", "aliases": []}]
    elif change == "modified":
        client.examples[0]["originals"][0]["text"] += " Never mind."
    else:
        client.examples[0]["originals"][0]["actor_role"] = "assistant"
    response = read(server, check=request)
    assert response["action"] == "reassess" and "error" in response and not client.trace
    assert "direction" not in response and "context" not in response


def test_limits_apply_before_generating_references(brain):
    add(brain, 0)
    client = Client(discover(brain))
    page = decision_context.for_host(client, None, connection="test")
    assert page["checks"]
    short = decision_context.for_host(client, None, connection="test", limit=len(page["context"]) - 1)
    assert "checks" not in short and not client.trace


def test_legacy_evidence_remains_unscoped_even_when_repeated(brain):
    add(brain, 0, condition=False)
    add(brain, 1, condition=False)
    client = Client(discover(brain))
    page = decision_context.for_host(client, None, connection="test")
    unscoped, = page["checks"]
    assert unscoped["basis"] == "unscoped" and "direction" not in unscoped


def test_invalid_metrics_and_caller_supplied_scope_are_not_accepted():
    request = dict(ref="a" * 24, fit="changed", stakes="routine")
    malformed = [dict(workspace="other"), dict(fit="maybe"), dict(stakes="safe"),
                 dict(observation=observation(*([(1, 2)] * 7))), dict(observation=observation((2, 3), margin=-1))]
    for invalid in (True, "3", float("nan"), float("inf"), None):
        malformed.append(dict(observation=observation((2, invalid))))
    for options in malformed:
        with pytest.raises(ValidationError):
            DecisionCheck.model_validate({**request, **options})


@pytest.mark.skipif(not embedded_database.available(), reason="embedded PostgreSQL required")
def test_real_http_erasure_between_handout_and_current_comparison(tmp_path, monkeypatch):
    directory = tmp_path / "brain"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MEMBRAIN_SEMANTIC", "0")
    project = workspace.label(str(tmp_path))
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            rows = ["I used a bell for calling the dog.", "At night the bell woke the neighbors."]
            for i, text in enumerate(rows):
                host.prompt_context(directory, "abc", text, turn_id=str(i), workspace=project)
                host.finish_turn(directory, "abc", "OK.", turn_id=str(i), workspace=project)
            server = create_server(client, directory=directory)
            a, b = _call(server, "memory_consolidate", {})["messages"]
            fields = dict(value="a bell", action="used", purpose="calling the dog", mode="use")
            claim = dict(choice=a["id"], quote=b["text"], kind="cost", condition={"quote": "At night"})
            saved = _call(server, "memory_consolidate", dict(cues=[
                dict(id=a["id"], cues=["dog"], experience=fields),
                dict(id=b["id"], cues=["noise"], experience=dict(outcome=claim))]))
            assert saved["linked_outcomes"] == [b["id"]]
            before = client.timeline()
            page = read(server)
            request = dict(ref=page["checks"][0]["ref"], fit="changed", stakes="routine",
                           observation=observation((7, 2), (5, 1)))
            assert read(server, check=request)["action"] == "use_current"
            assert client.timeline() == before
            erased = next(r for r in before["items"] if r["text"] == rows[1])
            client.forget([erased["event_id"]], kind="events", mode="erase_content",
                          expected_scope_generation=client.dashboard()["brain"]["scope_generation"])
            result = read(server, check=request)
            assert result["action"] == "reassess" and "direction" not in result and rows[1] not in str(result)
    finally:
        with suppress(desktop.DesktopError):
            desktop.stop(directory)
