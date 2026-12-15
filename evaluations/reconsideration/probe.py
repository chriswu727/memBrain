"""Compare revised interpretations in a real local host bridge using scripted annotations.

Eight independent tasks share two reviews. Each starts with four user reports
and later receives either a decision, another use or a confirmation of the
usual choice. The host supplies roles and cues but never the expected outcome.
"""
import asyncio
import json
import os
import socket
import tempfile
import time
from pathlib import Path

from membrain import desktop, host, local_profile, plugin
from membrain.mcp_server import create_server


def review(client, directory, tasks, steps, ids):
    rows = []
    for step in steps:
        for n, task in enumerate(tasks):
            session = f"task-{n}-stage-{step}"
            row = task[step]
            host.prompt_context(directory, session, row[0], turn_id="turn", include_source=True)
            host.finish_turn(directory, session, "OK.", turn_id="turn")
            rows.append((n, row))

    server = create_server(client, directory=directory)

    def call(**options):
        return asyncio.run(server.call_tool("memory_consolidate", options))[1]

    assert "memory_consolidate" in host.consolidation_notice(client)
    offer = call()
    assert [m["text"] for m in offer["messages"]] == [row[0] for _, row in rows]
    entries = []
    for (n, (_, purpose, action, value, mode, cue)), item in zip(rows, offer["messages"], strict=True):
        ids[n].append(item["id"])
        entries.append(dict(id=item["id"], cues=[cue], experience=dict(
            purpose=purpose, action=action, value=value, mode=mode)))
    result = call(cues=entries)
    print(json.dumps(dict(reviewed=result["experiences_indexed"], submitted=len(rows))))
    deadline = time.monotonic() + 90
    while True:
        status = client.dashboard()["status"]
        if not status["pending_jobs"] and not status.get("index_lag"):
            break
        if time.monotonic() >= deadline:
            raise TimeoutError("Indexing incomplete")
        time.sleep(0.2)


def measure(client, directory, tasks, ids, phase):
    events = {row["sequence"]: row["event_id"] for row in client.timeline(limit=200)["items"]}
    opening = plugin.session_start({"session_id": f"fresh-{phase}"}, directory) or ""
    print(json.dumps(dict(phase=phase, opening_characters=len(opening),
                          opening_conflicts=opening.count("no clear resolution"),
                          opening_exceptions=opening.count("one-off exception"))))
    for n, task in enumerate(tasks):
        keys = [events[seq] for seq in ids[n]]
        page = client.timeline(event_ids=keys, experiences=True)
        readings = page.get("experience_histories", [])
        history = readings[0] if len(readings) == 1 else {}
        single = client.timeline(event_ids=keys[:1], experiences=True, experience_context=True)
        recovered = single.get("experience_context", {}).get("history", {})
        # Search for a cue belonging only to the very first report.
        context = host.recall_context(client, task[0][-1], current_conversation="new") or ""
        expected = {"stop": "stopped", "switch": "changed"}.get(
            task[len(keys) - 1][4], "exception" if task[2][4] == "exception" else "uncertain")
        markers = dict(stopped=("that use stopped", "reports stopping"), changed=("a switch",),
                       exception=("one-off exception",), uncertain=("no clear resolution",))
        shown = any(marker in context for marker in markers[expected])
        # Include multiplicity when a user made the same statement twice.
        texts = [row[0] for row in task[:len(keys)]]
        complete = all(context.count(t) >= texts.count(t) for t in set(texts))
        foreign = any(row[0] in context for j, other in enumerate(tasks) if j != n for row in other)
        print(json.dumps(dict(phase=phase, task=n, expected=expected, state=history.get("state"),
                              full=[r["event_id"] for r in history.get("sources", [])] == keys,
                              expanded=[r["event_id"] for r in recovered.get("sources", [])] == keys,
                              direct=texts[0] in context, complete=complete, foreign=foreign,
                              qualified="Current choice unconfirmed" in context, hint=shown,
                              characters=len(context))))


def run(directory, tasks):
    with socket.socket() as a, socket.socket() as b:
        a.bind(("127.0.0.1", 0))
        b.bind(("127.0.0.1", 0))
        api, db = a.getsockname()[1], b.getsockname()[1]
    local_profile.ensure_profile(directory, api_port=api, database_port=db, database_engine="embedded")
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            ids = [[] for _ in tasks]
            for phase, steps in (("before", range(4)), ("after", [4])):
                review(client, directory, tasks, steps, ids)
                measure(client, directory, tasks, ids, phase)
    finally:
        desktop.stop(directory)


if __name__ == "__main__":
    os.environ.update(MEMBRAIN_SEMANTIC="0", MEMBRAIN_ACTIVITY_INFERENCE="0", PYTHON_DOTENV_DISABLED="1")
    data = json.loads(Path(__file__).with_name("blind.json").read_text(encoding="utf-8"))
    assert len(data) == 8 and all(len(task) == 5 for task in data)
    with tempfile.TemporaryDirectory(prefix="mb-revise-probe-") as root:
        run(Path(root) / "brain", data)
