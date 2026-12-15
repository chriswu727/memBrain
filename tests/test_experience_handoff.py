"""A later batch may link a reviewed report without changing its cues or assuming continuity."""
import time
from contextlib import suppress

import pytest
from test_experience_index import args, submit
from test_memory_consolidation import _call, _turn
from test_note_lineage import forget, write
from test_prior_experiences import FIRST, SECOND, proposal
from test_timeline import brain as brain

from membrain import desktop, embedded_database, host, plugin
from membrain.mcp_server import create_server
from membrain.relationship import add_boundary


@pytest.mark.integration
@pytest.mark.parametrize("block", ["erase", "suppress", "boundary", "note", "sensitive", "later"])
def test_one_hit_rechecks_both_sources_and_never_changes_ordinary_timeline_results(brain, block):
    (old, new), items, end = proposal(brain)
    submit(brain, items, end)

    def lookup(event, **options):
        return brain.timeline(event_ids=[event], experiences=True, **options)

    before = lookup(old)
    assert "experience_context" not in before and len(before["items"]) == 1
    for limits in ({"limit": 1}, {"max_characters": len(FIRST) + len(SECOND) - 1},
                   {"max_item_characters": 10}, {"conversation_id": "first"}, {"erasure": True}):
        assert "experience_context" not in lookup(old, experience_context=True, **limits)
    after = lookup(old, experience_context=True)
    assert after["items"] == before["items"]
    assert after["characters"] == len(FIRST) + len(SECOND)
    assert after["experience_context"]["original"]["text"] == SECOND
    assert lookup(new, experience_context=True)["experience_context"]["original"]["text"] == FIRST
    if block == "erase":
        forget(brain, [new])
    elif block == "suppress":
        forget(brain, [new], mode="suppress_recall")
    elif block == "boundary":
        add_boundary(*args(brain), "白板")
    elif block == "note":
        source = write(brain, SECOND, source_event_ids=[new])
        correction = brain.say("The board belongs to my sister.", conversation="third")
        write(brain, "The sister owns the board.", source_event_ids=[correction], replaces=[source["note_id"]])
    elif block == "sensitive":
        write(brain, SECOND, source_event_ids=[new], sensitive=True)
    else:
        brain.say("I stopped using sticky notes for grocery lists.", conversation="third")
    for event in (old, new):
        assert "experience_context" not in lookup(event, experience_context=True)


@pytest.mark.skipif(not embedded_database.available(), reason="embedded PostgreSQL required")
@pytest.mark.parametrize("agree", [False, True])
def test_two_mcp_sessions_with_disjoint_cues_and_only_one_search_hit(tmp_path, agree):
    directory = tmp_path / "brain"
    old = "I used cork for lining drawers."
    new = "我改用毛毡来铺抽屉底。"
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            first = create_server(client, directory=directory)
            _turn(directory, "a", old, "OK.", "one")
            batch = _call(first, "memory_consolidate", {})
            key = batch["messages"][0]["id"]
            saved = _call(first, "memory_consolidate", {"cues": [
                dict(id=key, cues=["cabinet padding"], experience=dict(
                    purpose="lining drawers", value="cork", action="used", mode="use"))]})
            assert saved["experiences_indexed"] == 1
        desktop.stop(directory)
        host.start(directory)
        with host.ready_client(directory) as client:
            second = create_server(client, directory=directory)
            _turn(directory, "b", new, "OK.", "two")
            # Exercise the ordinary session notice; no change to the consolidation threshold.
            for i in range(4):
                _turn(directory, "b", f"Please check page {i}.", "OK.", str(i))
            assert "memory_consolidate" in plugin.session_start({"session_id": "c"}, directory)
            batch = _call(second, "memory_consolidate", {})
            assert "earlier" in batch["instructions"] and "prior_source" not in str(batch)
            earlier, = batch["earlier"]
            assert earlier["id"] == key and earlier["text"] == old
            assert "cabinet padding" not in str(batch)
            assert batch["remaining"] == len(batch["messages"]) == 5
            assert "error" in _call(second, "memory_consolidate", {"cues": [dict(id=key, cues=["overwrite"])]})
            change = dict(purpose="铺抽屉底", value="毛毡", action="改用", mode="switch")
            if agree:
                change["same_purpose_as"] = key
            saved = _call(second, "memory_consolidate", {"cues": [
                dict(id=batch["messages"][0]["id"], cues=["家具防护"], experience=change)]})
            assert saved["experiences_indexed"] == 1 and saved["remaining"] == 0
            deadline = time.monotonic() + 60
            while True:
                status = client.dashboard()["status"]
                if not status["pending_jobs"] and not status.get("index_lag"):
                    break
                assert time.monotonic() < deadline
                time.sleep(0.2)
            for query, hit, other in [("cabinet padding", old, new), ("家具防护", new, old)]:
                context = host.recall_context(client, query, current_conversation="fresh")
                assert hit in context and (other in context) is agree, context
                assert ("a switch" in context) is agree and ("Current choice unconfirmed" in context) is agree
                if agree:
                    assert context.index(old) < context.index(new)
                    short = host.recall_context(client, query, current_conversation="fresh", limit=len(context) - 1)
                    assert hit in short and other not in short and "E1" not in short
            opening = plugin.session_start({"session_id": "next"}, directory)
            assert ("a switch" in opening) is agree
            _call(second, "memory_boundary", {"topic": "cork"})
            context = host.recall_context(client, "家具防护", current_conversation="fresh")
            assert new in context and old not in context and "a switch" not in context
    finally:
        with suppress(desktop.DesktopError):
            desktop.stop(directory)


@pytest.mark.skipif(not embedded_database.available(), reason="embedded PostgreSQL required")
def test_normal_review_can_reconstruct_an_entire_return_over_http(tmp_path, monkeypatch):
    from test_review_series import REPORTS

    monkeypatch.setenv("MEMBRAIN_SEMANTIC", "0")
    directory = tmp_path / "brain"
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            for n, (text, _) in enumerate(REPORTS):
                _turn(directory, f"conversation-{n}", text, "OK.", str(n))
            assert "memory_consolidate" in plugin.session_start({"session_id": "next"}, directory)
            server = create_server(client, directory=directory)
            offer = _call(server, "memory_consolidate", {})
            assert "same_task" in offer["instructions"]
            assert [m["session"] for m in offer["messages"]] == list(range(1, len(REPORTS) + 1))
            entries = [dict(id=m["id"], cues=["grocery supplies"], experience=dict(proposal))
                       for m, (_, proposal) in zip(offer["messages"], REPORTS, strict=True)]
            entries[0]["experience"]["same_task"] = [item["id"] for item in entries[1:]]
            saved = _call(server, "memory_consolidate", {"cues": entries})
            assert saved["experiences_indexed"] == len(entries) and saved["remaining"] == 0
            ids = [row["event_id"] for row in client.timeline()["items"]]
            change, = client.timeline(event_ids=ids, experiences=True)["experience_comparisons"]
            assert change["resumed"] and len(change["sources"]) == len(REPORTS)
            opening = plugin.session_start({"session_id": "fresh"}, directory)
            assert "return to an earlier choice" in opening and "Current choice unconfirmed" in opening
    finally:
        with suppress(desktop.DesktopError):
            desktop.stop(directory)
