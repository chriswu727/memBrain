"""Exercise the on-demand host decision tool, including its actual transport and budget."""
import asyncio
from contextlib import suppress

import httpx
import pytest
from test_decision_criteria import FIRST, OTHER, SECOND, prepare, report
from test_decision_discovery import discover
from test_memory_consolidation import _call
from test_timeline import brain as brain

from membrain import decision_context, desktop, embedded_database, host, workspace
from membrain.mcp_server import create_server


class Client:
    brain_id = "example"

    def __init__(self, examples):
        self.examples = examples
        self.boundaries = []
        self.trace = None

    def relationship_boundaries(self):
        return {"boundaries": self.boundaries}

    def decision_examples(self, *, workspace):
        return {"examples": self.examples}

    def trace_recall(self, ids):
        self.trace = ids


def test_no_model_supplied_scope_and_no_change_to_generic_mcp(tmp_path):
    client = Client([])
    server = create_server(client, directory=tmp_path)
    assert "memory_decisions" in server.instructions and "current requirements" in server.instructions
    tool, = [tool for tool in asyncio.run(server.list_tools()) if tool.name == "memory_decisions"]
    assert set(tool.inputSchema["properties"]) == {"check"} and tool.annotations.readOnlyHint
    assert not tool.inputSchema.get("required")
    for schema in tool.inputSchema.get("$defs", {}).values():
        assert not {"workspace", "brain_id", "user_id", "branch"} & schema.get("properties", {}).keys()
    assert "memory_decisions" not in {t.name for t in asyncio.run(create_server(client).list_tools())}
    assert "No complete" in _call(server, "memory_decisions", {})["context"]
    assert client.trace == []


@pytest.mark.parametrize("failure", ["boundary", "offline", "legacy"])
def test_read_failure_is_distinct_from_absence_and_does_not_fall_back(tmp_path, failure):
    class Offline(Client):
        def relationship_boundaries(self):
            return {} if failure == "boundary" else super().relationship_boundaries()

        def decision_examples(self, *, workspace):
            assert failure != "boundary"
            if failure == "offline":
                raise httpx.ConnectError("private connection detail")
            request = httpx.Request("GET", "http://localhost")
            raise httpx.HTTPStatusError("older service", request=request, response=httpx.Response(404))

    result = _call(create_server(Offline([]), directory=tmp_path), "memory_decisions", {})
    assert "could not be checked" in result["error"] and "context" not in result
    assert "private connection detail" not in str(result)


@pytest.mark.integration
@pytest.mark.parametrize("stance,hint", [(None, "tie-breaker"), ("counter", "Mixed priorities"),
                                         ("exception", "One-off exception")])
def test_complete_dated_originals_or_no_hint_and_no_trace(brain, stance, hint):
    ids = prepare(brain, stance)
    client = Client(discover(brain))
    rendered = decision_context.for_host(client, None)["context"]
    assert hint in rendered and "Use the current request first" in rendered
    assert client.trace == ids
    for item in client.examples[0]["originals"]:
        assert rendered.count(item["text"]) == 1
    assert decision_context.for_host(client, None, limit=len(rendered))["context"] == rendered
    short = decision_context.for_host(client, None, limit=len(rendered) - 1)
    assert hint not in str(short) and FIRST[2] not in str(short) and client.trace == []


@pytest.mark.integration
@pytest.mark.parametrize("fault", ["boundary", "missing", "revision", "workspace", "state", "quote", "duplicate"])
def test_malformed_or_restricted_counterexample_does_not_promote_support(brain, fault):
    prepare(brain, "counter")
    examples = discover(brain)
    client = Client(examples)
    witness = examples[0]["originals"][-1]
    view = examples[0]["criterion"]
    if fault == "boundary":
        client.boundaries = [{"id": "hidden", "topic": OTHER[0], "aliases": []}]
    elif fault == "missing":
        examples[0]["originals"].pop()
    elif fault == "revision":
        witness["revision"] += 1
    elif fault == "workspace":
        witness["workspaces"] = ["another"]
    elif fault == "state":
        view["criterion_state"] = "recurring"
    elif fault == "quote":
        view["sources"][-1]["reason"] = [0, 600]
    else:
        examples[0]["originals"].append(witness)
    result = decision_context.for_host(client, None)
    assert "No complete" in result["context"] and FIRST[2] not in str(result) and client.trace == []


@pytest.mark.skipif(not embedded_database.available(), reason="embedded PostgreSQL required")
def test_plugin_uses_its_own_project_and_withdraws_a_decision_over_http(tmp_path, monkeypatch):
    directory = tmp_path / "brain"
    project = tmp_path / "Workshop"
    project.mkdir()
    monkeypatch.chdir(project)
    monkeypatch.setenv("MEMBRAIN_SEMANTIC", "0")
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            rows = [report(*FIRST), report(*SECOND), report(*OTHER, "counter")]
            for n, (text, _) in enumerate(rows):
                session = f"example-{n}"
                host.prompt_context(directory, session, text, turn_id="turn", workspace=workspace.label(str(project)))
                host.finish_turn(directory, session, "OK.", turn_id="turn", workspace=workspace.label(str(project)))
            server = create_server(client, directory=directory)
            offer = _call(server, "memory_consolidate", {})
            entries = []
            for m, (text, proposal) in zip(offer["messages"], rows, strict=True):
                assert m["text"] == text
                if entries:
                    proposal["criterion"]["root"] = entries[0]["id"]
                entries.append(dict(id=m["id"], cues=["past project"], experience=proposal))
            assert _call(server, "memory_consolidate", {"cues": entries})["experiences_indexed"] == 3
            assert not client.decision_examples()["examples"]
            before = client.timeline()
            result = _call(server, "memory_decisions", {})["context"]
            assert "Mixed priorities" in result and all(t in result for t, _ in rows)
            assert client.timeline() == before
            client.forget([before["items"][0]["event_id"]], kind="events", mode="erase_content",
                          expected_scope_generation=client.dashboard()["brain"]["scope_generation"])
            assert "No complete" in _call(server, "memory_decisions", {})["context"]
    finally:
        with suppress(desktop.DesktopError):
            desktop.stop(directory)
