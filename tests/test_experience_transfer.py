"""A host can search by meaning before proposing a relationship between original reports."""
from contextlib import suppress

import pytest
from test_choice_outcomes import BAGS, FIRST, FRUIT, SECOND, TRAYS
from test_experience_index import args, batch, index, observe, submit
from test_memory_consolidation import _call
from test_note_lineage import forget, write
from test_outcome_discovery import clutter, followup
from test_prior_experiences import cues, pending
from test_timeline import brain as brain

from membrain import desktop, embedded_database, host, workspace
from membrain.mcp_server import create_server
from membrain.relationship import add_boundary

pytestmark = pytest.mark.integration

NEW = "我把薄荷摊在有孔的盘子上晾干，叶子还是压伤了。"
SEARCH = ["drying mint on trays", "impact damage bruising"]


def missing(brain):
    ids = followup(brain)
    brain.say(SECOND, conversation="herbs")
    index(brain, TRAYS)
    clutter(brain)
    brain.say(NEW, conversation="later")
    offer = pending(brain)
    assert all(e["text"] not in (FIRST, SECOND) for e in offer["earlier"])
    return ids, offer["items"][0]["sequence"]


def test_search_by_rephrased_effect_finds_the_choice_and_the_complete_cross_task_history(brain):
    _, seq = missing(brain)
    before = cues(brain)
    page = pending(brain, search={seq: SEARCH})
    found = {r["text"]: r for r in page["earlier"]}
    assert set(found) == {FIRST, SECOND}
    assert found[FIRST]["first_outcome"] == FRUIT["benefit"]
    assert found[FIRST]["later_outcomes"] == [{"choice": found[FIRST]["sequence"], "text": FRUIT["cost"]}]
    assert SEARCH[1] not in str(page)
    assert pending(brain)["remaining"] == 1 and cues(brain) == before
    assert not pending(brain, search={seq: ["volcano lava"]}).get("earlier")
    assert not pending(brain, search={seq + 1: SEARCH}).get("earlier")


def test_search_can_use_an_earlier_cue_in_another_script_without_showing_it(brain):
    brain.say(FIRST)
    rows, end = batch(brain, BAGS)
    rows[0]["cues"] = ["Упаковка фруктов"]
    submit(brain, rows, end)
    clutter(brain)
    brain.say(NEW, conversation="later")
    seq = pending(brain)["items"][0]["sequence"]
    page = pending(brain, search={seq: ["упаковка"]})
    assert [item["text"] for item in page["earlier"]] == [FIRST]
    assert "упаковка" not in str(page).casefold()


def test_search_omits_a_removed_history_even_with_matching_search_terms(brain):
    ids, seq = missing(brain)
    forget(brain, ids[-1:])
    assert FIRST not in str(pending(brain, search={seq: SEARCH}))


@pytest.mark.parametrize("reason", ["actor", "workspace", "boundary", "sensitive"])
def test_search_cannot_expand_access(brain, reason):
    ids = followup(brain)
    if reason == "sensitive":
        write(brain, FIRST, source_event_ids=ids[:1], sensitive=True)
    if reason == "boundary":
        add_boundary(*args(brain), "mesh bags")
    fields = {"actor": {"actor_ref": "other"}, "workspace": {"workspace_ref": "elsewhere"}}.get(reason, {})
    observe(brain, NEW, "later", **fields)
    seq = pending(brain)["items"][0]["sequence"]
    assert not pending(brain, search={seq: SEARCH + ["mesh bags"]}).get("earlier")


def test_invalid_search_or_an_attempt_to_mix_search_and_write_never_saves_a_cue():
    state = {"sources": {5: "token"}, "search_snapshot": "snapshot"}
    valid = dict(id=5, phrases=["tarnish"])
    for invalid in ([], [valid] * 2, [dict(valid, id=True)], [dict(valid, id=4)], [dict(valid, phrases=[" "])],
                    [dict(valid, phrases=["x" * 81])], [dict(valid, phrases=["x"] * 5)], [dict(valid, extra=1)]):
        assert "error" in host.consolidate(None, handed_out=state, search=invalid)
    assert "error" in host.consolidate(None, search=[valid])
    assert "error" in host.consolidate(None, cues=[], handed_out=state, search=[valid])
    assert "error" in host.consolidate(None, reviewed_through=5, handed_out=state, search=[valid])


@pytest.mark.skipif(not embedded_database.available(), reason="embedded PostgreSQL required")
def test_search_then_confirm_across_languages_and_tasks_with_no_extra_write(tmp_path, monkeypatch):
    directory = tmp_path / "brain"
    project = workspace.label(str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MEMBRAIN_SEMANTIC", "0")
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            server = create_server(client, directory=directory)

            def review(**kw):
                return _call(server, "memory_consolidate", kw)

            def collect(values):
                for n, text in enumerate(values):
                    session = f"sample-{n}-{len(text)}"
                    host.prompt_context(directory, session, text, turn_id="1", workspace=project)
                    host.finish_turn(directory, session, "OK.", turn_id="1", workspace=project)
                return review()

            def save(page, annotations):
                return review(cues=[dict(id=m["id"], cues=["garden supplies"], experience=e)
                                    for m, e in zip(page["messages"], annotations, strict=True)])

            page = collect([FIRST, FRUIT["benefit"], FRUIT["cost"]])
            root = page["messages"][0]["id"]
            save(page, [BAGS] + [dict(outcome=dict(choice=root, kind=k, quote=FRUIT[k]))
                                 for k in ("benefit", "cost")])
            tasks = ["drawing maps", "translations", "carving", "navigation", "sculpture"]
            page = collect([SECOND] + [f"I used paper for {t}." for t in tasks])
            save(page, [TRAYS] + [dict(purpose=t, action="used", value="paper", mode="use") for t in tasks])
            page = collect([NEW])
            assert "search=" in page["instructions"] and FIRST not in str(page) and SECOND not in str(page)
            seq = page["messages"][0]["id"]
            query = [dict(id=seq, phrases=SEARCH)]
            assert "error" in review(cues=[], search=query)
            result = review(search=query)
            assert SEARCH[1] not in str(result) and NEW not in str(result)
            old = {r["text"]: r for r in result["earlier"]}
            assert set(old) == {FIRST, SECOND}
            assert old[FIRST]["later_outcomes"] == [dict(choice=root, text=FRUIT["cost"])]
            assert "error" in review(search=query)
            assert client.pending_message_cues()["remaining"] == 1
            assert NEW not in _call(server, "memory_decisions", {})["context"]
            saved = save(page, [dict(outcome=dict(choice=old[SECOND]["id"], kind="cost",
                                                   quote=NEW, compare_to=old[FIRST]["id"]))])
            assert saved["linked_outcomes"] == [seq] and saved["remaining"] == 0
            context = _call(server, "memory_decisions", {})["context"]
            assert all(t in context for t in (FIRST, SECOND, *FRUIT.values(), NEW)) and SEARCH[1] not in context
            # The visible batch must still match before a new comparison is shown.
            next_page = collect(["Some leaves are still whole."])
            query = [dict(id=next_page["messages"][0]["id"], phrases=SEARCH)]
            collect_new = "An additional report is waiting."
            host.prompt_context(directory, "extra", collect_new, turn_id="2", workspace=project)
            host.finish_turn(directory, "extra", "OK.", turn_id="2", workspace=project)
            assert "error" in review(search=query)
            assert "error" in review(cues=[])
            assert "error" in review(cues=[], reviewed_through=query[0]["id"])
            assert client.pending_message_cues()["remaining"] == 2
    finally:
        with suppress(desktop.DesktopError):
            desktop.stop(directory)
