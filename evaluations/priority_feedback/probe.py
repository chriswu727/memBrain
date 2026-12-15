"""Compare installed plugins after standalone feedback. No model or generated recommendation."""
import json
import os
import runpy
import socket
import tempfile
from pathlib import Path

from membrain import desktop, host, local_profile, plugin, workspace
from membrain.mcp_server import create_server

# Reuse the preceding comparison's collection, MCP and unrelated-traffic paths.
transfer = runpy.run_path(str(Path(__file__).resolve().parents[1] / "transfer" / "probe.py"))
call = transfer["call"]
EXPECTED = {"confirm": "confirmed", "limit": "conditional", "replace": "revised", "reject": "withdrawn"}


def clarify(directory, client, tasks, project):
    comments = [task["feedback"][0] for task in tasks]
    messages = [row[0] for row in comments] + [f"What is {n} squared?" for n in range(10, 13)]
    for i, text in enumerate(messages):
        session = f"feedback-{i}"
        host.prompt_context(directory, session, text, turn_id="turn", workspace=project)
        host.finish_turn(directory, session, "OK.", turn_id="turn", workspace=project)
    server = create_server(client, directory=directory)
    assert "memory_consolidate" in host.consolidation_notice(client)
    offer = call(server, "memory_consolidate")
    assert [m["text"] for m in offer["messages"]] == messages
    roots = {m["text"]: m["id"] for m in offer.get("earlier", []) if m.get("criterion_root")}
    entries = []
    for i, (_, kind, quote, cue) in enumerate(comments):
        root = roots.get(tasks[i]["reports"][0][0])
        entry = dict(id=offer["messages"][i]["id"], cues=[cue], experience=None)
        if root and "experience.feedback" in offer["instructions"]:
            entry["experience"] = {"feedback": dict(root=root, kind=kind, quote=quote)}
        entries.append(entry)
    saved = call(server, "memory_consolidate", cues=entries)
    size = sum(len(json.dumps(obj, ensure_ascii=False, separators=(",", ":"))) for obj in (offer, {"cues": entries}))
    print(json.dumps(dict(offered=sum(t["reports"][0][0] in roots for t in tasks),
                          linked=saved.get("experiences_indexed", 0), review_characters=size,
                          receipts=len(saved.get("linked_feedback", [])),
                          unconfirmed=len(saved.get("unconfirmed_feedback", [])))))
    return {item["text"]: item["event_id"] for item in client.timeline(limit=10)["items"]}


def measure(client, server, tasks, ids, group, phase, opening=""):
    context = call(server, "memory_decisions")["context"]
    print(json.dumps(dict(group=group, phase=phase, tool_characters=len(context))))
    for i, task in enumerate(tasks):
        words, kind, _, _ = task["feedback"][0]
        originals = [row[0] for row in task["reports"]]
        expected = "mixed" if len(originals) == 3 else "recurring"
        if phase != "before":
            originals.append(words)
            expected = EXPECTED[kind]
        keys = [ids[text] for text in originals]
        full = client.timeline(event_ids=keys, experiences=True).get("decision_criteria", [])
        view = full[0] if len(full) == 1 else {}
        hit = client.timeline(event_ids=keys[:1], experiences=True, experience_context=True)
        linked = hit.get("experience_context", {}).get("criterion", {})

        def correct(result):
            return (result.get("criterion_state") == expected
                    and [ref["event_id"] for ref in result.get("sources", [])] == keys)

        print(json.dumps(dict(task=group * 2 + i, phase=phase, expected=expected, state=view.get("criterion_state"),
                              full=correct(view), from_first=correct(linked),
                              cited=all(t in context for t in originals), in_opening=words in opening,
                              feedback_label=f"user feedback · {kind}]" in context and words in context)))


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
            ids = transfer["review"](client, server, directory, tasks, project)
            measure(client, server, tasks, ids, group, "before")
            ids.update(clarify(directory, client, tasks, project))
            measure(client, server, tasks, ids, group, "after")
            transfer["fill"](client, project)
            opening = plugin.session_start({"session_id": "later", "cwd": os.getcwd()}, directory) or ""
            assert "integers" in opening
            measure(client, server, tasks, ids, group, "later", opening)
            client.forget([ids[tasks[0]["feedback"][0][0]]], kind="events", mode="erase_content",
                          expected_scope_generation=client.dashboard()["brain"]["scope_generation"])
            left = call(server, "memory_decisions")["context"]
            print(json.dumps(dict(group=group, erased=tasks[0]["feedback"][0][0] not in left,
                                  withdrawn=all(row[0] not in left for row in tasks[0]["reports"]),
                                  other_intact=all(row[0] in left for row in tasks[1]["reports"]))))
    finally:
        desktop.stop(directory)


if __name__ == "__main__":
    os.environ.update(MEMBRAIN_SEMANTIC="0", MEMBRAIN_ACTIVITY_INFERENCE="0", PYTHON_DOTENV_DISABLED="1")
    data = json.loads(Path(__file__).with_name("blind.json").read_text(encoding="utf-8"))
    assert len(data) == 8 and all(len(t["feedback"]) == 1 for t in data)
    for n in range(4):
        with tempfile.TemporaryDirectory(prefix="mb-evolve-probe-") as root:
            run(Path(root) / "brain", data[2 * n:2 * n + 2], n)
