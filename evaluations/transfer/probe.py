"""Measure evidence available for new tasks, without asking a model to choose or answer."""
import asyncio
import json
import os
import socket
import tempfile
import time
from pathlib import Path

from membrain import desktop, host, local_profile, plugin, workspace
from membrain.mcp_server import create_server


def call(server, name, **args):
    result = asyncio.run(server.call_tool(name, args))[1]
    assert "error" not in result, result
    return result


def review(client, server, directory, tasks, project):
    rows = [(i, row) for step in range(3) for i, task in enumerate(tasks)
            for row in task["reports"][step:step + 1]]
    messages = [row[0] for _, row in rows]
    if len(messages) < 5:
        messages.append("What is the square root of 625?")
    for i, text in enumerate(messages):
        session = f"past-{i}"
        host.prompt_context(directory, session, text, turn_id="turn", workspace=project, include_source=True)
        host.finish_turn(directory, session, "OK.", turn_id="turn", workspace=project)
    assert "memory_consolidate" in host.consolidation_notice(client)
    offer = call(server, "memory_consolidate")
    assert [m["text"] for m in offer["messages"]] == messages
    entries, roots = [], {}
    for (i, (_, purpose, action, value, mode, cue, quote, stance)), message in zip(
            rows, offer["messages"][:len(rows)], strict=True):
        claim = dict(quote=quote, stance=stance)
        if i in roots:
            claim["root"] = roots[i]
        else:
            roots[i] = message["id"]
        entries.append(dict(id=message["id"], cues=[cue], experience=dict(
            purpose=purpose, action=action, value=value, mode=mode, criterion=claim)))
    saved = call(server, "memory_consolidate", cues=entries)
    assert saved["experiences_indexed"] == len(rows)
    items = client.timeline(limit=100)["items"]
    page = client.timeline(event_ids=[item["event_id"] for item in items], experiences=True)
    print(json.dumps(dict(indexed=len(rows), criteria=len(page.get("decision_criteria", [])))))
    return {item["text"]: item["event_id"] for item in items}


def fill(client, project):
    """Put the earlier decisions outside the opening history budget in both arms."""
    noise = dict(source_revision=1, producer_ref="fixture", actor_role="user", actor_ref="user",
                 workspace_ref=project, event_kind="message", delivery_state="received", interpretation_hint="unknown",
                 occurred_time={"start": None, "end": None, "precision": "unknown", "basis": "unknown"},
                 parent_source_event_keys=[])
    events = []
    for i in range(42):
        numbers = ", ".join(str(20017 + 173 * i + j * 57) for j in range(32))
        text = f"Which of these integers are prime? {numbers}"
        events.append(dict(noise, source_event_key=f"noise-{i}", content=dict(media_type="text/plain", text=text)))
    client.action("observe", {"idempotency_key": "arithmetic", "events": events},
                  conversation_id="arithmetic", branch_id="main")
    cursor = client.timeline(limit=1)["items"][0]["sequence"]
    client.write_message_cues([], reviewed_through_sequence=cursor)
    deadline = time.monotonic() + 120
    while True:
        status = client.dashboard()["status"]
        if not status["pending_jobs"] and not status.get("index_lag"):
            return
        if time.monotonic() > deadline:
            raise TimeoutError("Indexing incomplete")
        time.sleep(0.2)


def measure(client, server, directory, tasks, group, project, ids):
    tools = {tool.name for tool in asyncio.run(server.list_tools())}
    offered = "memory_decisions" in tools
    assert offered == ("memory_decisions" in server.instructions)
    opening = plugin.session_start({"session_id": "fresh", "cwd": os.getcwd()}, directory) or ""
    assert "integers" in opening
    for n, task in enumerate(tasks):
        originals = [row[0] for row in task["reports"]]
        other = [row[0] for row in tasks[1 - n]["reports"]]
        expected = {"counter": "Mixed priorities", "exception": "One-off exception"}.get(
            task["reports"][-1][-1], "Possible tie-breaker")
        # No ground truth, old cue, choice or tradeoff name is provided to the new tool.
        for case in ("task", "override"):
            query = task[case]
            auto = host.recall_context(client, query, current_conversation="fresh", workspace=project) or ""
            search = call(server, "memory_recall", query=query)["context"]
            standard = "\n".join([opening, auto, search])
            # Scripted tool routing. This cannot measure whether a real host would call or skip the tool.
            extra = ""
            if offered and case == "task" and not all(t in standard for t in originals):
                extra = call(server, "memory_decisions")["context"]
            print(json.dumps(dict(task=2 * group + n, case=case, opening=sum(t in opening for t in originals),
                                  automatic=sum(t in auto for t in originals), search=sum(t in search for t in originals),
                                  usual=all(t in standard for t in originals), extra=len(extra),
                                  complete=all(t in standard or t in extra for t in originals),
                                  additional_group=all(t in extra for t in other), guidance=expected in extra,
                                  citations=all(t in extra for t in originals),
                                  ordinary_chars=len(auto) + len(search))))
    if offered:
        removed = tasks[0]["reports"][-1][0]
        client.forget([ids[removed]], kind="events", mode="erase_content",
                      expected_scope_generation=client.dashboard()["brain"]["scope_generation"])
        remaining = call(server, "memory_decisions")["context"]
        print(json.dumps(dict(group=group, withdrawn=all(r[0] not in remaining for r in tasks[0]["reports"]),
                              other_intact=all(r[0] in remaining for r in tasks[1]["reports"]))))


def run(directory, tasks, group):
    with socket.socket() as a, socket.socket() as b:
        a.bind(("127.0.0.1", 0))
        b.bind(("127.0.0.1", 0))
        api, db = a.getsockname()[1], b.getsockname()[1]
    local_profile.ensure_profile(directory, api_port=api, database_port=db, database_engine="embedded")
    project = workspace.label(os.getcwd())
    assert project
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            server = create_server(client, directory=directory)
            ids = review(client, server, directory, tasks, project)
            fill(client, project)
            measure(client, server, directory, tasks, group, project, ids)
    finally:
        desktop.stop(directory)


if __name__ == "__main__":
    os.environ.update(MEMBRAIN_SEMANTIC="0", MEMBRAIN_ACTIVITY_INFERENCE="0", PYTHON_DOTENV_DISABLED="1")
    data = json.loads(Path(__file__).with_name("blind.json").read_text(encoding="utf-8"))
    assert len(data) == 8
    for i in range(4):
        with tempfile.TemporaryDirectory(prefix="mb-transfer-probe-") as root:
            run(Path(root) / "brain", data[2 * i:2 * i + 2], i)
