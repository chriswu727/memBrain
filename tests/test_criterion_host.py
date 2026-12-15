"""A host can revise a tentative cross-task criterion without storing a new preference."""
from contextlib import suppress

import pytest
from test_automatic_reports import Handout
from test_compact_return import RankedHits
from test_decision_criteria import FIRST, OTHER, SECOND, prepare, read, report
from test_experience_index import args, batch, submit
from test_memory_consolidation import _call, _turn
from test_note_lineage import forget
from test_prior_experiences import cues, pending
from test_timeline import brain as brain

from membrain import desktop, embedded_database, experience_comparisons, host, message_cues, plugin
from membrain.mcp_server import create_server


@pytest.mark.parametrize("supported", [False, True])
def test_criterion_requires_a_compatible_handout_and_never_caches_user_words(supported):
    client, state = Handout(), {}
    text, proposal = report(*FIRST)
    client.offer["items"][0]["text"] = text
    if supported:
        client.offer["supports_criteria"] = True
    offer = host.consolidate(client, handed_out=state)
    assert ("experience.criterion" in offer["instructions"]) == supported
    assert FIRST[2] not in str(state)
    host.consolidate(client, [{"id": 7, "cues": ["writing"], "experience": proposal}], handed_out=state)
    assert ("criterion" in client.written[0]["experience"]) == supported
    assert not state


@pytest.mark.integration
@pytest.mark.parametrize("later", [False, True])
def test_a_counterexample_in_the_original_session_still_counts(brain, later):
    text, proposal = report(*OTHER, "counter")
    if later:
        ids = prepare(brain)
        ids.append(brain.say(text, conversation="day-0"))
        root, = [item for item in pending(brain)["earlier"] if "reason" in item]
        proposal.update(prior_source=root["prior_source"])
        proposal["criterion"]["root"] = root["sequence"]
        submit(brain, *batch(brain, proposal))
    else:
        a, left = report(*FIRST)
        b, right = report(*SECOND)
        ids = [brain.say(a), brain.say(b, conversation="other"), brain.say(text)]
        items, end = batch(brain, left, right, proposal)
        for item in items[1:]:
            item["experience"]["criterion"]["root"] = items[0]["sequence"]
        submit(brain, items, end)
    view, = read(brain, ids)["decision_criteria"]
    assert view["criterion_state"] == "mixed"
    assert [ref["event_id"] for ref in view["sources"]] == ids


@pytest.mark.integration
def test_criterion_never_loses_a_challenge_to_a_guess_or_budget(brain, monkeypatch):
    ids = prepare(brain, "counter")
    brain.service.embedding_provider = object()
    monkeypatch.setattr(experience_comparisons, "pairs", lambda _, groups: [list(groups)[:2]])
    assert not read(brain, ids).get("experience_comparisons")
    client = RankedHits(brain, monkeypatch)
    first = client.context(ids[:1])
    assert "mixed priorities" in first and "E3 (counter)" in first
    assert all(reason in first for _, _, reason in (FIRST, SECOND, OTHER))
    assert client.traces[-1] == ids and client.context(ids[::-1]) == first
    short = client.context(ids[:1], limit=len(first) - 1)
    assert "mixed priorities" not in short and FIRST[2] in short and OTHER[2] not in short
    assert client.traces[-1] == ids[:1]


@pytest.mark.integration
@pytest.mark.parametrize("block", ["erase", "suppress", "damaged", "clear"])
def test_losing_a_challenge_withdraws_the_whole_hint(brain, block):
    ids = prepare(brain, "counter")
    before = cues(brain)
    if block == "clear":
        message_cues.write(*args(brain), [{"event_id": ids[-1], "cues": []}])
    elif block == "damaged":
        with brain.service.database.transaction(brain.principal) as conn:
            conn.execute("UPDATE memory_message_cues SET experience=experience-'stance' "
                         "WHERE brain_id=%s AND event_id=%s", (brain.brain, ids[-1]))
    else:
        forget(brain, ids[-1:], mode="erase_content" if block == "erase" else "suppress_recall")
    page = read(brain, ids[:1], experience_context=True)
    assert not page.get("experience_context") and ids[-1] not in str(page)
    assert not read(brain, ids).get("decision_criteria")
    if block != "damaged":
        after = cues(brain)
        for key in ids[:2]:
            old = before[key]
            for field in ("criterion_key", "criterion_proof", "reason", "stance"):
                del old["experience"][field]
            assert after[key] == old


@pytest.mark.skipif(not embedded_database.available(), reason="embedded PostgreSQL required")
def test_normal_review_revises_a_cross_task_criterion_over_http(tmp_path, monkeypatch):
    directory = tmp_path / "brain"
    monkeypatch.setenv("MEMBRAIN_SEMANTIC", "0")
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            root = None
            first, second = report(*FIRST), report(*SECOND)
            for stage, rows in enumerate([[first, second], [report(*OTHER, "counter")]]):
                for n, (text, _) in enumerate(rows):
                    _turn(directory, f"decision-{stage}-{n}", text, "OK.", str(n))
                server = create_server(client, directory=directory)
                offer = _call(server, "memory_consolidate", {})
                assert "experience.criterion" in offer["instructions"]
                if stage:
                    prior, = [m for m in offer["earlier"] if m.get("criterion_root")]
                    assert prior["text"] == first[0] and prior["id"] == root
                else:
                    root = offer["messages"][0]["id"]
                entries = []
                for m, (text, proposal) in zip(offer["messages"], rows, strict=True):
                    assert m["text"] == text
                    if m["id"] != root:
                        proposal["criterion"]["root"] = root
                    entries.append(dict(id=m["id"], cues=["decision context"], experience=proposal))
                saved = _call(server, "memory_consolidate", {"cues": entries})
                assert saved["experiences_indexed"] == len(rows)
                opening = plugin.session_start({"session_id": f"fresh-{stage}"}, directory)
                assert ("mixed priorities" if stage else "possible shared decision criterion") in opening
                assert "Current choice unconfirmed" in opening
    finally:
        with suppress(desktop.DesktopError):
            desktop.stop(directory)
