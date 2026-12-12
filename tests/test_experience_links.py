"""A deliberate search may follow one link between original user statements from different conversations."""
import asyncio

import pytest
from service_harness import turns as turns
from test_recall_windows import Client
from test_vector_jobs import drain

from membrain import host
from membrain.experience_links import VERSION
from membrain.helpers import uid
from membrain.mcp_server import create_server

pytestmark = pytest.mark.integration

QUESTION = "riverside festival tickets"
ANCHOR = "Our riverside festival tickets use the Kestrel Amber print batch."
DETAIL = "For Kestrel Amber use matte paper and leave the back blank."


def setup_search(turns, detail=DETAIL, anchor=ANCHOR):
    missing = turns.observe(detail, conversation="earlier")
    turns.observe("The Kestrel exhibit opens after lunch.", conversation="unrelated")
    match = turns.observe(anchor, conversation="planning")
    drain(turns)
    turns.conversation = "later"
    return Client(turns), match["event_id"], missing["event_id"]


def search(client, query=QUESTION, **options):
    return host.recall_context(client, query, current_conversation="later", deliberate=True, related=True,
                               boundaries=[], **options)


@pytest.mark.parametrize("query,anchor,detail", [
    (QUESTION, ANCHOR, DETAIL),
    ("河岸音乐节的入场券", "河岸音乐节的入场券用 Kestrel Amber 印刷批次。", DETAIL),
    ("downtown studio flowers", "Our downtown studio flowers come from 青栎花园。", "青栎花园每周二送到前台。"),
])
def test_opt_in_link_recovers_another_conversation_and_traces_both_originals(turns, query, anchor, detail):
    client, seed, linked = setup_search(turns, detail, anchor)
    ordinary = host.recall_context(client, query, deliberate=True, boundaries=[])
    assert anchor in ordinary and detail not in ordinary
    assert client.traced == [seed]
    automatic = host.recall_context(client, query, related=True, boundaries=[])
    assert detail not in automatic
    result = host.recall(client, query, deliberate=True, related=True)
    assert result["outcome"] == "completed", result
    items = result["result"]["items"]
    assert len(items) == 2, [(x["memory"]["statement"], x["rank_signals"]) for x in items]
    signal, = items[1]["rank_signals"]
    assert signal["method"] == "association" and signal["model_or_index_version"] == VERSION
    assert signal["linked_from_memory_id"] == items[0]["memory"]["memory_id"]
    assert items[1]["memory"]["evidence_refs"][0]["event_id"] == linked
    assert result["result"]["usage"]["embedding_calls"] == 0
    text = search(client, query)
    assert detail in text and anchor in text and "related by shared terms" in text
    assert "exhibit" not in text
    assert set(client.traced) == {seed, linked}
    short = search(client, query, limit=len(ordinary) + 1)
    assert detail not in short and client.traced == [seed]


@pytest.mark.parametrize("which,length", [("anchor", 401), ("detail", 700)])
def test_long_statements_are_verified_and_shown_in_full(turns, which, length):
    # The request is capped at 400 code points, including any statement prefix it covers.
    original = ANCHOR if which == "anchor" else DETAIL
    prefix = "user user (direct_statement): "
    padding = (" on archival paper" * 50)[:length - len(prefix) - len(original)]
    full = original[:-1] + padding + "."
    client, seed, child = setup_search(turns, **{which: full})
    result = search(client)
    assert full in result and "related by shared terms" in result
    assert set(client.traced) == {seed, child}


@pytest.mark.parametrize("damage", [None, "boundary", "overruled", "missing", "workspace"])
def test_semantic_excerpt_uses_the_original_message_for_link_checks(turns, monkeypatch, damage):
    prefix = "The private ledger is locked away. "
    client, seed, child = setup_search(turns, anchor=prefix + ANCHOR)
    recall, timeline = client.recall, client.timeline

    def semantic(query, **options):
        # Exercise the normal fresh-window read without requiring an embedding model.
        response = recall(query, **options)
        hit = response["result"]["items"][0]
        start = hit["memory"]["statement"].index("riverside")
        hit["matched_statement_span"] = {"start": start, "end": start + len("riverside"),
                                         "unit": "unicode_code_point"}
        return response

    def messages(**options):
        response = timeline(**options)
        if damage == "missing":
            response["items"] = [row for row in response["items"] if row["event_id"] != seed]
        for row in response["items"]:
            if row["event_id"] == seed and damage == "overruled":
                row["superseded_by"] = {"note_id": "correction"}
            if row["event_id"] == seed and damage == "workspace":
                row["workspaces"] = ["another-project"]
        return response

    monkeypatch.setattr(client, "recall", semantic)
    monkeypatch.setattr(client, "timeline", messages)
    boundaries = [{"id": "topic", "topic": "ledger"}] if damage == "boundary" else []
    result = host.recall_context(client, QUESTION, current_conversation="later", deliberate=True,
                                 related=True, boundaries=boundaries) or ""
    assert "ledger" not in result
    if damage is None:
        assert ANCHOR in result and "excerpt" in result and seed in client.traced
    assert (DETAIL in result) is (damage is None)
    assert (child in client.traced) is (damage is None)


@pytest.mark.parametrize("which", ["anchor", "detail"])
def test_forgetting_either_end_breaks_the_link(turns, which):
    client, seed, linked = setup_search(turns)
    assert DETAIL in search(client)
    turns.action("forget", {"idempotency_key": uid(), "selector": {
        "kind": "events", "ids": [seed if which == "anchor" else linked]},
        "mode": "erase_content", "expected_scope_generation": turns.scope_generation()})
    assert DETAIL not in (search(client) or "")
    assert linked not in client.traced

@pytest.mark.parametrize("topic", ["print batch", "matte paper"])
def test_either_end_can_be_out_of_bounds(turns, topic):
    client, _, linked = setup_search(turns)
    result = host.recall_context(client, QUESTION, current_conversation="later", deliberate=True, related=True,
                                 boundaries=[{"id": "topic", "topic": topic}])
    assert DETAIL not in (result or "")
    assert linked not in client.traced


@pytest.mark.parametrize("damage", ["offline", "edit", "overruled", "hash", "workspace", "branch", "revision"])
def test_both_current_sources_are_required(turns, monkeypatch, damage):
    client, seed, child = setup_search(turns)
    read = client.recall_windows
    timeline = client.timeline

    def windows(requests, query):
        if damage == "offline":
            raise OSError("offline")
        result = read(requests, query)
        if damage == "hash":
            result["items"][1]["evidence_ref"]["source_content_sha256"] = "0" * 64
        if damage == "revision":
            result["items"][1]["revision"] += 1
        if damage == "branch":
            result["items"] = result["items"][1:]
        return result

    def messages(**options):
        response = timeline(**options)
        for item in response["items"]:
            if item["event_id"] == child and damage == "edit":
                item["text"] = "An unrelated replacement for the old conversation."
            if item["event_id"] == seed and damage == "overruled":
                item["superseded_by"] = {"note_id": "new"}
            if item["event_id"] == child and damage == "workspace":
                item["workspaces"] = ["another-project"]
        return response

    monkeypatch.setattr(client, "recall_windows", windows)
    monkeypatch.setattr(client, "timeline", messages)
    result = search(client) or ""
    assert DETAIL not in result and "unrelated replacement" not in result
    assert child not in client.traced


def test_only_the_related_statement_is_shown(turns):
    client, _, _ = setup_search(turns, detail=DETAIL + " A separate personal journal is locked away.")
    result = search(client)
    assert DETAIL in result and "journal" not in result


def test_a_full_lexical_pool_does_not_hide_a_distinctive_pair(turns):
    turns.observe(" ".join(f"Riverside festival invoice number {n}." for n in range(275)), conversation="invoices")
    client, _, child = setup_search(turns)
    result = search(client)
    assert DETAIL in result
    assert child in client.traced


def test_assistant_speech_and_links_of_links_are_not_extra_evidence(turns):
    client, seed, linked = setup_search(turns)
    turns.observe("For Kestrel Amber a glossy finish would be nice.", role="assistant", delivery="delivered",
                  conversation="suggestions")
    turns.observe("Matte paper is available from the building manager.", conversation="third")
    drain(turns)
    text = search(client)
    assert DETAIL in text and "glossy" not in text and "building manager" not in text
    assert set(client.traced) == {seed, linked}


def test_a_missing_timeline_never_injects_unchecked_linked_text(turns, monkeypatch):
    client, _, linked = setup_search(turns)
    def unavailable(**options):
        raise OSError("offline")
    monkeypatch.setattr(client, "timeline", unavailable)
    assert DETAIL not in (search(client) or "")
    assert linked not in client.traced


@pytest.mark.parametrize("end", ["anchor", "detail"])
def test_revising_the_original_event_removes_the_old_association(turns, end):
    turns.observe(DETAIL, source_key="printer", conversation="earlier")
    turns.observe(ANCHOR, source_key="brief", conversation="planning")
    drain(turns)
    turns.conversation = "later"
    client = Client(turns)
    assert DETAIL in search(client)
    if end == "anchor":
        turns.observe("Our riverside festival tickets are now digital.", source_key="brief",
                      revision=2, conversation="planning")
    else:
        turns.observe("The artwork was withdrawn.", source_key="printer", revision=2, conversation="earlier")
    drain(turns)
    assert DETAIL not in (search(client) or "")


@pytest.mark.parametrize("options", [
    {"intent": "exact_quote"}, {"intent": "episode"}, {"evidence_mode": "prior_record_check",
                                                          "evidence_cutoff": {"mode": "through_sequence",
                                                                              "through_sequence": 2}},
    {"world_filter": ["hypothetical"]},
])
def test_ordinary_filters_still_apply_when_related_is_requested(turns, options):
    client, _, _ = setup_search(turns)
    result = client.recall(QUESTION, related=True, **options)
    assert result["outcome"] == "completed"
    assert DETAIL not in result["result"]["model_context"]


def test_a_different_branch_of_the_target_conversation_is_out_of_scope(turns):
    turns.branch = "private"
    turns.observe(DETAIL, conversation="later")
    turns.branch = "main"
    turns.observe(ANCHOR, conversation="planning")
    drain(turns)
    turns.conversation = "later"
    result = Client(turns).recall(QUESTION, related=True)
    assert result["outcome"] == "completed"
    assert ANCHOR in result["result"]["model_context"]
    assert DETAIL not in result["result"]["model_context"]


def test_related_never_hops_through_a_hidden_anchor(turns):
    client, _, child = setup_search(turns)
    assert DETAIL in search(client)
    result = host.recall_context(client, QUESTION, current_conversation="planning", deliberate=True,
                                 related=True, boundaries=[])
    assert DETAIL not in (result or "") and child not in client.traced


@pytest.mark.parametrize("show_anchor", [False, True])
def test_a_link_requires_the_actual_anchor_in_the_rendered_excerpt(turns, monkeypatch, show_anchor):
    prefix = "Our riverside festival tickets are ready. " + "Office paperwork was checked. " * 40
    client, seed, child = setup_search(turns, anchor=prefix + ANCHOR)
    # Both the first and last sentence match the query. Equal scores can break either way by memory ID.
    # Exercise both window positions independently of those generated IDs.
    sources = host._sources

    def choose_excerpt(*args, **kwargs):
        return [(event, (len(prefix) if show_anchor else 0) if event == seed else start)
                for event, start in sources(*args, **kwargs)]

    monkeypatch.setattr(host, "_sources", choose_excerpt)
    result = search(client) or ""
    assert (ANCHOR in result) is show_anchor
    assert (DETAIL in result) is show_anchor
    assert (child in client.traced) is show_anchor


def test_a_related_source_is_not_expanded_to_its_full_message_in_model_context(turns):
    client, _, _ = setup_search(turns, detail=DETAIL + " A separate personal journal is locked away.")
    response = client.recall(QUESTION, related=True)
    assert response["outcome"] == "completed"
    context = response["result"]["model_context"]
    assert DETAIL in context and "not confirmation" in context and "journal" not in context


def test_local_mcp_search_opts_in_without_changing_id_or_reply_searches(turns, tmp_path):
    client, _, _ = setup_search(turns)
    server = create_server(client, directory=tmp_path)

    def tool(**options):
        return asyncio.run(server.call_tool("memory_recall", {"query": QUESTION, **options}))[1]

    assert DETAIL not in tool()["context"]
    assert DETAIL in tool(related=True)["context"]
    assert DETAIL not in tool(related=True, my_replies=True)["context"]
    assert DETAIL not in str(tool(related=True, with_ids=True)["records"])


def test_an_unanswered_question_is_not_a_second_report(turns):
    client, _, child = setup_search(turns, detail="Should Kestrel Amber use glossy paper?")
    assert "glossy" not in search(client) and child not in client.traced
