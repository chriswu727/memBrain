"""A prediction has to predate the choice and be scored against a real, later report."""
import json
from contextlib import suppress

import pytest
from test_memory_consolidation import _call

from membrain import desktop, embedded_database, host, workspace
from membrain.mcp_server import create_server

pytestmark = pytest.mark.integration


def turn(directory, project, session, text):
    context = host.prompt_context(directory, session, text, turn_id="1", workspace=project, include_source=True)
    host.finish_turn(directory, session, "OK.", turn_id="1", workspace=project)
    return context


def add(server, directory, project, i, stance, root=None, ticket=None):
    value = ["a bell", "a chime", "a horn", "a whistle", "a buzzer", "a gong"][i]
    purpose = ["calling dogs", "opening class", "finding keys", "ending games", "signaling breaks",
               "starting races"][i]
    text = "At home it woke the neighbors." if stance == "cost" else "At home it saved time."
    turn(directory, project, f"choice-{i}", f"I used {value} for {purpose}.")
    turn(directory, project, f"result-{i}", text)
    page = _call(server, "memory_consolidate", {})
    a, b = page["messages"][-2:]
    fields = dict(value=value, purpose=purpose, action="used", mode="use")
    claim = dict(choice=a["id"], kind=stance, quote=text, condition=dict(quote="At home"))
    if root:
        claim["compare_to"] = root[0]
        claim["condition"]["same_as"] = root[1]
    cues = [dict(id=m["id"], cues=[]) for m in page["messages"][:-2]]
    cues += [dict(id=a["id"], cues=["alert"], experience=fields),
             dict(id=b["id"], cues=["alert"], experience=dict(outcome=claim))]
    if ticket:
        cues[-1]["prediction"] = ticket
    receipt = _call(server, "memory_consolidate", dict(cues=cues))
    assert receipt["linked_outcomes"] == [b["id"]], receipt
    return root or (a["id"], b["id"]), receipt


@pytest.mark.skipif(not embedded_database.available(), reason="embedded PostgreSQL required")
def test_from_missed_forecast_to_revised_direction_and_erasure(tmp_path, monkeypatch):
    directory = tmp_path / "brain"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MEMBRAIN_SEMANTIC", "0")
    project = workspace.label(str(tmp_path))
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            server = create_server(client, directory=directory)
            root, _ = add(server, directory, project, 0, "benefit")
            add(server, directory, project, 1, "benefit", root)
            for i in (2, 3, 4):
                context = turn(directory, project, f"question-{i}", "Which alarm should I choose now?")
                capture = json.JSONDecoder().raw_decode(context.split("recording_capture=", 1)[1])[0]
                check, = _call(server, "memory_decisions", {})["checks"]
                args = dict(ref=check["ref"], fit="match", stakes="routine")
                plan = _call(server, "memory_decisions", dict(check=args))
                if i == 2:
                    assert plan["direction"] == "benefit"
                else:
                    assert plan["action"] == "verify"
                    args["observation"] = dict(goal="minimize", margin=0, pairs=[
                        dict(trial=t, baseline=1, option=2) for t in (1, 2)])
                forecast = _call(server, "memory_decisions", dict(check=dict(args, recording_capture=capture)))
                root, receipt = add(server, directory, project, i, "cost", root, forecast["prediction"])
                assert len(receipt["linked_predictions"]) == 1
                server = create_server(client, directory=directory)
                info, = _call(server, "memory_decisions", {})["checks"]
                assert info["feedback"]["misses"] == 1
                assert info["feedback"]["hits"] == i-2
            assert info["basis"] == "recalibrated" and info["direction"] == "cost"
            plan = _call(server, "memory_decisions", dict(check=dict(args, ref=info["ref"], observation=None)))
            assert plan["action"] == "use_history" and plan["direction"] == "cost"
            missed = next(r for r in client.timeline()["items"] if "horn" in r["text"])
            client.forget([missed["event_id"]], kind="events", mode="erase_content",
                          expected_scope_generation=client.dashboard()["brain"]["scope_generation"])
            assert "checks" not in _call(server, "memory_decisions", {})
    finally:
        with suppress(desktop.DesktopError):
            desktop.stop(directory)


def test_single_use_bound_to_current_source_and_scope():
    from membrain.prediction_feedback import Predictions

    pending = Predictions()
    window = dict(scope_generation=2, recording_revision=3, through=10)
    verdict = dict(action="use_current", direction="benefit")
    claim = dict(compare_to=1, condition=dict(same_as=2), choice=11)
    proposal = dict(scope_generation=2, recording_revision=3, outcome=claim)

    def issue():
        return pending.issue("brain", window, 1, 2, verdict)

    for invalid in (dict(proposal, scope_generation=3), dict(proposal, recording_revision=4),
                    dict(proposal, outcome=dict(claim, choice=10)),
                    dict(proposal, outcome=dict(claim, compare_to=3)),
                    dict(proposal, outcome=dict(claim, condition=dict(same_as=4)))):
        ticket = issue()
        assert pending.take("brain", ticket, invalid) is None
        assert pending.take("brain", ticket, proposal) is None
    assert pending.take("other", issue(), proposal) is None
    assert Predictions().take("brain", issue(), proposal) is None
    oldest = issue()
    tickets = [issue() for _ in range(32)]
    assert pending.take("brain", oldest, proposal) is None
    assert pending.take("brain", tickets[0], proposal) == dict(through=10, direction="benefit", via="use_current")
    assert pending.take("brain", tickets[0], proposal) is None


def test_repeated_pilot_errors_block_further_pilots_and_allow_direct_verification():
    from membrain.decision_check import DecisionCheck, evaluate
    from membrain.prediction_feedback import feedback

    choices = {i: dict(event_id=i, purpose=[0, 1], value=[1, 2]) for i in range(3, 11, 2)}
    items = {i: dict(text=letter * 2, conversation_id=i) for i, letter in zip(choices, "abcd", strict=True)}
    reports = [dict(choice=n, sequence=n+1, stance="cost",
                    prediction=dict(through=n-1, direction="benefit" if n < 7 else "cost",
                                    via="use_current" if n < 7 else "use_target")) for n in choices]

    def review(rows):
        history = dict(confidence="supported", direction="cost", basis="independent_choices")
        feedback(rows, choices, items, history, "")
        return history

    one = review([reports[0], dict(reports[0], sequence=5)])
    assert one["feedback"] == dict(hits=0, misses=1) and "direction" not in one
    assert "unreliable_trials" not in one
    both = review(reports[:2])
    assert both["unreliable_trials"]
    request = dict(ref="c"*24, fit="match", stakes="routine")
    pilots = dict(goal="maximize", margin=0, pairs=[dict(trial=i, baseline=2, option=1) for i in (1, 2)])
    for pairs in (None, pilots):
        plan = evaluate(both, DecisionCheck(**request, observation=pairs))
        assert plan["action"] == "reassess" and "direction" not in plan
    direct = dict(pilots, on_target=True)
    assert evaluate(both, DecisionCheck(**request, observation=direct))["direction"] == "cost"
    critical = dict(request, stakes="consequential")
    assert "direction" not in evaluate(both, DecisionCheck(**critical, observation=direct))
    recovered = review(reports[:3])
    assert recovered["unreliable_trials"] and recovered["basis"] == "observed_recovery"
    assert evaluate(recovered, DecisionCheck(**request))["direction"] == "cost"
    assert evaluate(recovered, DecisionCheck(**dict(request, fit="unknown")))["action"] == "reassess"
    assert review(reports)["basis"] == "observed_recovery"
    # Two predictions made before seeing either result cannot establish sequential recovery.
    reports[1]["prediction"]["via"] = "use_target"
    assert review(reports)["basis"] == "recalibrated"
    reports[-1]["prediction"]["through"] = reports[-2]["prediction"]["through"]
    assert review(reports)["confidence"] == "limited"


@pytest.mark.skipif(not embedded_database.available(), reason="embedded PostgreSQL required")
def test_lost_ticket_and_bad_capture_do_not_create_feedback(tmp_path, monkeypatch):
    directory = tmp_path / "brain"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MEMBRAIN_SEMANTIC", "0")
    project = workspace.label(str(tmp_path))
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            server = create_server(client, directory=directory)
            root, _ = add(server, directory, project, 0, "benefit")
            add(server, directory, project, 1, "benefit", root)
            check, = _call(server, "memory_decisions", {})["checks"]
            args = dict(ref=check["ref"], fit="match", stakes="routine", recording_capture="wrong")
            assert "prediction" not in _call(server, "memory_decisions", dict(check=args))
            root, receipt = add(server, directory, project, 2, "cost", root, "a"*24)
            assert receipt["unconfirmed_predictions"] and not receipt["linked_predictions"]
            after, = _call(server, "memory_decisions", {})["checks"]
            assert after["basis"] == "conflict" and "feedback" not in after
    finally:
        with suppress(desktop.DesktopError):
            desktop.stop(directory)


@pytest.mark.skipif(not embedded_database.available(), reason="embedded PostgreSQL required")
def test_ticket_binds_selected_example_even_with_another_group_last(tmp_path, monkeypatch):
    directory = tmp_path / "brain"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MEMBRAIN_SEMANTIC", "0")
    project = workspace.label(str(tmp_path))
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            server = create_server(client, directory=directory)
            add(server, directory, project, 5, "cost")
            root, _ = add(server, directory, project, 0, "benefit")
            add(server, directory, project, 1, "benefit", root)
            context = turn(directory, project, "request", "Which alarm now?")
            capture = json.JSONDecoder().raw_decode(context.split("recording_capture=", 1)[1])[0]
            first, second = _call(server, "memory_decisions", {})["checks"]
            assert first["example"] == 1 and second["example"] == 2
            assert first["setting"] == second["setting"] == "S1"
            args = dict(ref=first["ref"], fit="match", stakes="routine", recording_capture=capture)
            forecast = _call(server, "memory_decisions", dict(check=args))
            _, receipt = add(server, directory, project, 2, "cost", root, forecast["prediction"])
            assert receipt["linked_predictions"] == receipt["linked_outcomes"]
            updated, other = _call(server, "memory_decisions", {})["checks"]
            assert updated["feedback"]["misses"] == 1 and "feedback" not in other
    finally:
        with suppress(desktop.DesktopError):
            desktop.stop(directory)
