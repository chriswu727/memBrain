"""Follow a return to a former choice without treating an intervening exception as a vote."""
import time
from contextlib import suppress

import pytest
from test_experience_continuity_access import CHOICES, TEXTS, reviewed
from test_experience_index import histories, index
from test_memory_consolidation import _call, _turn
from test_note_lineage import forget
from test_timeline import brain as brain

from membrain import desktop, embedded_database, experience_render, host, plugin
from membrain.mcp_server import create_server

RETURN = "return to an earlier choice"
database = pytest.mark.integration


@database
@pytest.mark.parametrize("gap", [2, 3, 4])
def test_only_independent_sessions_after_the_matched_stop_confirm_a_return(brain, gap):
    # Move the exception before, immediately after or between the two uses following a stop.
    order = [0, 1, 3, 4, 5]
    order.insert(gap, 2)
    ids = []
    for step in order:
        ids.append(brain.say(TEXTS[step], conversation=f"s-{step}"))
        index(brain, CHOICES[step])
    history, = histories(brain, ids)
    refs = history["sources"]
    assert history["resumed"] and history["conversations"] == 2
    assert history["return_evidence"] == {
        key: refs[order.index(i)]["sequence"]
        for key, i in zip(("earlier", "stop", "first", "confirmed"), [0, 3, 4, 5], strict=True)}
    assert [s["state"] for s in history["evolution"]] == [
        "changed", "stopped", "uncertain", "exception" if gap == 4 else "pattern"]
    forget(brain, [ids[0]])
    current, = histories(brain, ids[1:])
    assert "return_evidence" not in current and not current.get("resumed")


@database
@pytest.mark.parametrize("reason", ["old_exception", "different", "same_session", "stop_session", "twice", "conflict"])
def test_weak_or_conflicting_evidence_cannot_establish_a_return(brain, reason):
    steps = [(TEXTS[i], CHOICES[i], f"session-{i}") for i in [0, 1, 3, 4, 5]]
    other = ("I used pen for figure drawing.", dict(CHOICES[0], value="pen"), "other")
    if reason == "old_exception":
        steps[0] = ("Once I used charcoal for figure drawing.", dict(CHOICES[0], mode="exception"), "early")
    elif reason == "different":
        steps[-1] = other
    elif reason == "same_session":
        steps[-1] = (*steps[-1][:2], steps[-2][2])
    elif reason == "stop_session":
        steps[-2] = (*steps[-2][:2], steps[2][2])
    elif reason == "twice":
        stop = ("I stopped using pen for figure drawing.", dict(CHOICES[3], value="pen"))
        steps[2:3] = [other, (*stop, "one"), (*stop, "two")]
    else:
        steps.insert(3, other)
    ids = [brain.say(text, conversation=session) for text, _, session in steps]
    index(brain, *(fields for _, fields, _ in steps))
    history, = histories(brain, ids)
    assert history["state"] == "uncertain"
    assert "return_evidence" not in history and not history.get("resumed")


@database
def test_all_reports_must_share_one_verified_action_reading(brain):
    # The literal reader shortens only the first quote. The host captured
    # the same complete verb phrase both times.
    ids = [brain.say("I used the slate for line drawing."),
           brain.say("At rehearsal I used the slate for line drawing.", conversation="next")]
    role = dict(action="used the", value="slate", purpose="line drawing", mode="use")
    index(brain, role, role)
    history, = histories(brain, ids)
    assert history["state"] == "pattern"
    assert [s["action"] for s in history["sources"]] == [[2, 6], [15, 23]]
    ids.append(brain.say("I used a slate for line drawing.", conversation="last"))
    index(brain, dict(role, action="used a"))
    assert not histories(brain, ids)  # One pair agrees on "used", another on "used the".
    with brain.service.database.transaction(brain.principal) as conn:
        conn.execute("UPDATE memory_message_cues SET experience=experience || %s::jsonb "
                     "WHERE brain_id=%s AND event_id=%s",
                     ('{"quoted_action_end": 13}', brain.brain, ids[0]))
    forget(brain, ids[-1:])
    assert not histories(brain, ids[:2])


@database
def test_claims_must_reference_the_right_visible_reports(brain):
    ids = reviewed(brain)
    history, = histories(brain, ids)
    items = {m["event_id"]: m for m in brain.timeline(event_ids=ids)["items"]}
    ordered = [(items[key], "- [user] " + items[key]["text"], "") for key in ids]
    notice, _ = experience_render.annotate([history], ordered, items, 1000)
    assert RETURN in notice and "E4" in notice and "E5 and E6" in notice
    forged = {**history, "return_evidence": dict(history["return_evidence"], earlier=items[ids[1]]["sequence"])}
    assert not experience_render.annotate([forged], ordered, items, 1000)[0]
    context = {"history": history, "originals": [items[key] for key in ids[1:]]}
    witness = {ids[0]: items[ids[0]]}
    assert experience_render.supplement(context, witness, set(witness), lambda _: True)
    extra = dict(items[ids[-1]], event_id="different")
    context["originals"][-1] = extra
    assert not experience_render.supplement(context, witness, set(witness), lambda _: True)


@pytest.mark.skipif(not embedded_database.available(), reason="embedded database required")
def test_mcp_single_hit_reconstructs_each_stage_and_forgetting_undoes_it(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMBRAIN_SEMANTIC", "0")  # A test installation downloads no model.
    directory = tmp_path / "brain"
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            for i, (text, role) in enumerate(zip(TEXTS, CHOICES, strict=True)):
                _turn(directory, f"session-{i}", text, "OK.", "one")
                server = create_server(client, directory=directory)
                batch = _call(server, "memory_consolidate", {})
                message, = batch["messages"]
                entry = dict(id=message["id"], cues=["atelier" if i == 0 else f"tool{i}"], experience=role)
                saved = _call(server, "memory_consolidate", {"cues": [entry]})
                assert saved["experiences_indexed"] == 1
            deadline = time.monotonic() + 90
            while True:
                status = client.dashboard()["status"]
                if not status["pending_jobs"] and not status.get("index_lag"):
                    break
                assert time.monotonic() < deadline
                time.sleep(0.2)

            def recall(**opts):
                return host.recall_context(client, "atelier", **opts) or ""

            full = recall(current_conversation="new")
            for context in (full, recall(deliberate=True, notes=True),
                            plugin.session_start({"session_id": "fresh"}, directory)):
                assert all(text in context for text in TEXTS)
                assert RETURN in context and "Current choice unconfirmed" in context
                assert "E3 (exception)" in context and "E4 (stop)" in context
            for short in (recall(current_conversation="new", limit=len(full) - 1),
                          recall(current_conversation="session-2"), recall(replies=True)):
                assert TEXTS[0] in short and TEXTS[3] not in short and RETURN not in short and "E1" not in short
            last = next(row for row in client.timeline()["items"] if row["text"] == TEXTS[-1])
            removed = client.forget([last["event_id"]], kind="events", mode="erase_content",
                                    expected_scope_generation=client.dashboard()["brain"]["scope_generation"],
                                    conversation_id=last["conversation_id"])
            assert removed["outcome"] == "completed"
            after = recall(current_conversation="new")
            assert TEXTS[-1] not in after and RETURN not in after
            assert "no clear resolution" in after and TEXTS[3] in after
    finally:
        with suppress(desktop.DesktopError):
            desktop.stop(directory)
