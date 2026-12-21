"""A result only informs a later choice under the conditions supported by its sources."""
from contextlib import suppress
from copy import deepcopy

import pytest
from test_choice_outcomes import choice, outcome
from test_compact_return import RankedHits
from test_decision_context import Client
from test_decision_discovery import discover
from test_experience_index import args, submit
from test_memory_consolidation import _call
from test_note_lineage import forget
from test_prior_experiences import cues, pending
from test_timeline import brain as brain

from membrain import decision_context, desktop, embedded_database, host, workspace
from membrain.mcp_server import create_server
from membrain.relationship import add_boundary

pytestmark = pytest.mark.integration

TASKS = [
    ("a cloth cover", "storing shoes", "At home the shoes stayed dry.", "At home", "benefit"),
    ("a linen wrap", "keeping books", "在家里书一直是干的。", "在家里", "benefit"),
    ("a canvas sack", "packing tools", "On the trail my tools got soaked.", "On the trail", "cost"),
    ("a wool bag", "transporting maps", "During hikes the maps got wet.", "During hikes", "cost"),
    ("a cotton sleeve", "protecting prints", "At home the prints got damp.", "At home", "cost"),
    ("a fabric case", "carrying cards", "In my house the cards stayed dry.", "In my house", "benefit"),
]


def add(brain, n, *, same=None, session=None, condition=True, compare=True):
    value, purpose, text, setting, stance = TASKS[n]
    brain.say(f"I used {value} for {purpose}.", conversation=session or f"choice-{n}")
    brain.say(text, conversation=f"result-{n}")
    page = pending(brain)
    a, b = page["items"]
    earlier = next((r for r in page.get("earlier", []) if r.get("outcome_root")), None)
    if n and compare:
        assert earlier
    use = choice(page, a, dict(value=value, purpose=purpose, action="used", mode="use"))
    effect = outcome(page, b, a, stance, earlier if compare else None)
    if condition:
        clause = {"quote": setting}
        if same is not None:
            clause["same_as"] = same
        effect["experience"]["outcome"]["condition"] = clause
    receipt = submit(brain, [use, effect], page["through_sequence"])
    assert receipt["linked_outcomes"] == [b["sequence"]]
    return b["sequence"]


def render(brain):
    return decision_context.for_host(Client(discover(brain)), None)["context"]


def test_different_settings_preserve_learning_but_a_local_counterexample_reopens_it(brain):
    home = add(brain, 0)
    assert "S1: benefit lacks independent confirmation" in render(brain)
    add(brain, 1, same=home)
    assert "S1: recurring benefit" in render(brain)
    hike = add(brain, 2)
    page = render(brain)
    assert "S1: recurring benefit" in page and "S2: cost lacks independent confirmation" in page
    add(brain, 3, same=hike)
    assert "S2: recurring cost" in render(brain)
    add(brain, 4, same=home)
    page = render(brain)
    assert "S1: conflicting results" in page and "S2: recurring cost" in page
    assert "recurring benefit" not in page
    # The next positive report cannot vote away a counterexample.
    add(brain, 5, same=home)
    final = render(brain)
    assert "S1: conflicting results" in final and "S2: recurring cost" in final
    assert all(t[2] in final for t in TASKS)
    assert len(discover(brain)[0]["originals"]) == 12
    assert all("At home" not in str(row["experience"]) for row in cues(brain).values())


def test_same_session_or_missing_scope_cannot_silently_strengthen_a_rule(brain):
    home = add(brain, 0)
    add(brain, 1, same=home, session="choice-0")
    assert "recurring benefit" not in render(brain)
    add(brain, 2, condition=False)
    assert "Unscoped counterevidence" in render(brain)


@pytest.mark.parametrize("block", ["boundary", "erase", "tamper", "budget"])
def test_removing_a_counterexample_cannot_restore_a_winning_side(brain, block):
    home = add(brain, 0)
    add(brain, 1, same=home)
    add(brain, 4, same=home)
    examples = deepcopy(discover(brain))
    group = examples[0]["criterion"]
    assert "conflicting results" in render(brain)
    if block == "boundary":
        add_boundary(*args(brain), "damp")
        assert not discover(brain)
    elif block == "erase":
        forget(brain, [group["sources"][-1]["event_id"]])
        assert not discover(brain)
    else:
        limit = len(render(brain))
        if block == "tamper":
            group["sources"][-1]["setting"]["root"] = group["sources"][-1]["sequence"]
        else:
            limit -= 1
        client = Client(examples)
        assert "No complete" in decision_context.for_host(client, None, limit=limit)["context"]
        assert not client.trace


def test_identical_condition_words_can_block_but_never_establish_transfer(brain):
    home = add(brain, 0)
    add(brain, 1, same=home)
    add(brain, 4)
    assert "overlapping counterevidence" in render(brain) and "recurring benefit" not in render(brain)


def test_old_repeated_observations_are_reconsidered_after_an_unscoped_counterexample(brain):
    add(brain, 0, condition=False)
    add(brain, 1, condition=False)
    assert "Similar benefits" in render(brain)
    add(brain, 2, condition=False)
    assert "Suspend transfer" in render(brain)


def test_a_contrary_observation_without_a_setting_blocks_an_apparent_local_win(brain):
    home = add(brain, 0)
    add(brain, 1, same=home)
    add(brain, 2, condition=False)
    assert "Unscoped counterevidence" in render(brain) and "recurring benefit" not in render(brain)


def test_ordinary_recall_agrees_with_decision_tool_after_a_counterexample(brain, monkeypatch):
    home = add(brain, 0)
    add(brain, 1, same=home)
    add(brain, 4, same=home)
    ids = [ref["event_id"] for ref in discover(brain)[0]["criterion"]["sources"]]
    client = RankedHits(brain, monkeypatch)
    text = client.context(ids[-1:])
    assert "S1: conflicting results" in text and "S1: conflicting results" in render(brain)
    assert 'S1 "At home"' in text and client.traces[-1] == ids


@pytest.mark.parametrize("bad", ["chain", "missing", "different_effect", "wrong_quote", "fragment", "self", "stale"])
def test_invalid_condition_never_becomes_an_unqualified_vote(brain, bad):
    home = add(brain, 0)
    second = add(brain, 1, same=home)
    if bad == "different_effect":
        other = add(brain, 2, compare=False)
    value, purpose, text, setting, stance = TASKS[4]
    brain.say(f"I used {value} for {purpose}.", conversation="last")
    new = brain.say(text, conversation="report")
    page = pending(brain)
    a, b = page["items"]
    root = next(r for r in page["earlier"] if r.get("first_outcome") == TASKS[0][2])
    use = choice(page, a, dict(value=value, purpose=purpose, action="used", mode="use"))
    entry = outcome(page, b, a, stance, root)
    proposal = entry["experience"]
    condition = dict(quote=setting, same_as=home)
    if bad == "chain":
        condition["same_as"] = second
    elif bad == "missing":
        condition["same_as"] = a["sequence"]
    elif bad == "different_effect":
        condition["same_as"] = other
    elif bad == "wrong_quote":
        condition["quote"] = "At work"
    elif bad == "fragment":
        condition["quote"] = "hom"
    elif bad == "self":
        condition["same_as"] = b["sequence"]
    elif bad == "stale":
        proposal["comparison_source"] = "0" * 64
    proposal["outcome"]["condition"] = condition
    saved = submit(brain, [use, entry], page["through_sequence"])
    assert saved["linked_outcomes"] == [] and not cues(brain)[new]["experience"]


def test_an_oversized_group_is_withheld_whole_even_if_the_last_report_would_change_the_advice(brain):
    home = add(brain, 0)
    add(brain, 1, same=home)
    for n in range(13):
        text = f"At home trial {n} went fine."
        brain.say(text, conversation=f"followup-{n}")
        page = pending(brain)
        root = page["earlier"][0]
        entry = outcome(page, page["items"][0], root, "benefit")
        entry["experience"]["outcome"]["condition"] = dict(quote="At home", same_as=home)
        saved = submit(brain, [entry], page["through_sequence"])
        assert saved["linked_outcomes"] == [entry["sequence"]]
        if n == 11:
            assert len(discover(brain)[0]["originals"]) == 16
    assert not discover(brain)

@pytest.mark.skipif(not embedded_database.available(), reason="embedded PostgreSQL required")
def test_another_host_session_can_revise_the_original_setting_without_rewriting_history(tmp_path, monkeypatch):
    directory = tmp_path / "brain"
    project = workspace.label(str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MEMBRAIN_SEMANTIC", "0")
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            home = None
            for stage, tasks in enumerate((TASKS[:2], TASKS[2:4], TASKS[4:5])):
                server = create_server(client, directory=directory)
                for n, (value, purpose, result, _, _) in enumerate(tasks):
                    session = f"session-{stage}-{n}"
                    for turn, text in enumerate((f"I used {value} for {purpose}.", result)):
                        host.prompt_context(directory, session, text, turn_id=str(turn), workspace=project)
                        host.finish_turn(directory, session, "OK.", turn_id=str(turn), workspace=project)
                page = _call(server, "memory_consolidate", {})
                assert "same_as" in page["instructions"]
                messages = page["messages"]
                if stage:
                    prior = next(row for row in page["earlier"] if row.get("outcome_root"))
                    assert prior["conditions"][0]["position"] == 1
                    assert prior["conditions"][0]["root"] == home
                    root = prior["id"]
                else:
                    root, home = messages[0]["id"], messages[1]["id"]
                entries = []
                for n, (value, purpose, text, when, kind) in enumerate(tasks):
                    a, b = messages[2 * n:2 * n + 2]
                    condition = dict(quote=when)
                    if stage == 2:
                        condition["same_as"] = prior["conditions"][0]["root"]
                    elif n:
                        condition["same_as"] = messages[1]["id"]
                    claim = dict(choice=a["id"], kind=kind, quote=text, condition=condition)
                    if a["id"] != root:
                        claim["compare_to"] = root
                    entries.append(dict(id=a["id"], cues=[purpose], experience=dict(
                        action="used", purpose=purpose, value=value, mode="use")))
                    entries.append(dict(id=b["id"], cues=["moisture"], experience={"outcome": claim}))
                saved = _call(server, "memory_consolidate", {"cues": entries[::-1]})
                assert saved["linked_outcomes"] == [r["id"] for r in messages[1::2]]
                context = _call(server, "memory_decisions", {})["context"]
                assert ("S1: conflicting results" if stage == 2 else "S1: recurring benefit") in context
                if stage:
                    assert "S2: recurring cost" in context
    finally:
        with suppress(desktop.DesktopError):
            desktop.stop(directory)

@pytest.mark.parametrize("direction", ["benefit", "cost"])
def test_only_new_independent_trials_can_support_a_revised_direction(brain, monkeypatch, direction):
    home = add(brain, 0)
    add(brain, 1, same=home)
    add(brain, 4, same=home)
    for value, purpose in [("an envelope", "mailing prints"), ("a padded box", "moving albums")]:
        brain.say(f"I used {value} for {purpose}.", conversation=purpose)
        text = f"At home {value} " + ("kept everything dry." if direction == "benefit" else "let moisture in.")
        brain.say(text, conversation=purpose)
        page = pending(brain)
        a, b = page["items"]
        item = choice(page, a, dict(value=value, purpose=purpose, action="used", mode="use"))
        result = outcome(page, b, a, direction, page["earlier"][0])
        result["experience"]["outcome"]["condition"] = dict(quote="At home", same_as=home)
        assert submit(brain, [item, result], page["through_sequence"])["linked_outcomes"]
        if value == "an envelope":
            assert "Suspend transfer" in render(brain)
    expected = f"recent {direction} after conflicting results"
    context = render(brain)
    assert expected in context and TASKS[4][2] in context and TASKS[0][2] in context
    ids = [r["event_id"] for r in discover(brain)[0]["criterion"]["sources"]]
    assert expected in RankedHits(brain, monkeypatch).context(ids[-1:])
    # A later contrary result from a previous trial puts the guidance on hold again.
    message = "At home I had a different outcome this time."
    brain.say(message, conversation="update")
    page = pending(brain)
    delayed = outcome(page, page["items"][0], page["earlier"][0], "benefit" if direction == "cost" else "cost")
    delayed["experience"]["outcome"]["condition"] = dict(quote="At home", same_as=home)
    assert submit(brain, [delayed], page["through_sequence"])["linked_outcomes"]
    assert "Suspend transfer" in render(brain) and expected not in render(brain)


def test_late_feedback_on_old_trials_cannot_reactivate_a_disputed_lesson(brain):
    home = add(brain, 0)
    add(brain, 1, same=home)
    add(brain, 4, same=home)
    for i in range(2):
        brain.say(f"At home I was still happy with item {i}.", conversation=f"late-{i}")
        page = pending(brain)
        entry = outcome(page, page["items"][0], page["earlier"][i], "benefit")
        entry["experience"]["outcome"]["condition"] = dict(quote="At home", same_as=home)
        assert submit(brain, [entry], page["through_sequence"])["linked_outcomes"]
    assert "Suspend transfer" in render(brain)
