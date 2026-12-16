"""Paired plugin comparison using scripted host decisions and real local storage."""
import json
import os
import runpy
import socket
import sys
import tempfile
from pathlib import Path

from membrain import desktop, host, local_profile, plugin, workspace
from membrain.mcp_server import create_server

transfer = runpy.run_path(str(Path(__file__).resolve().parents[1] / "transfer" / "probe.py"))
call = transfer["call"]


def review(client, directory, project, tasks, stage, arm):
    rows = [t[stage][n] for n in range(2) for t in tasks]
    messages = [row[0] for row in rows] + ["How many minutes are in a week?"]
    for i, text in enumerate(messages):
        session = f"{stage}-{i}"
        host.prompt_context(directory, session, text, turn_id="turn", workspace=project)
        host.finish_turn(directory, session, "OK.", turn_id="turn", workspace=project)
    server = create_server(client, directory=directory)
    assert "memory_consolidate" in host.consolidation_notice(client)
    offer = call(server, "memory_consolidate")
    assert [m["text"] for m in offer["messages"]] == messages
    capable = "experience.outcome" in offer["instructions"]
    assert capable == (arm != "prior")
    earlier = {m["text"]: m["id"] for m in offer.get("earlier", [])}
    entries = []
    for i, row in enumerate(rows):
        entry = dict(id=offer["messages"][i]["id"], cues=[row[-1]], experience=None)
        if stage == "choices":
            _, purpose, action, value, _ = row
            entry["experience"] = dict(purpose=purpose, action=action, value=value, mode="use")
        elif capable:
            choices = tasks[i % 2]["choices"]
            target = earlier.get(choices[i // 2][0])
            if target:
                claim = dict(choice=target, kind=row[1], quote=row[0])
                if arm == "compare" and i >= 2 and choices[0][0] in earlier:
                    claim["compare_to"] = earlier[choices[0][0]]
                entry["experience"] = {"outcome": claim}
        entries.append(entry)
    saved = call(server, "memory_consolidate", cues=entries)
    size = sum(len(json.dumps(obj, ensure_ascii=False, separators=(",", ":"))) for obj in (offer, {"cues": entries}))
    print(json.dumps(dict(stage=stage, indexed=saved.get("experiences_indexed", 0),
                          earlier=len(earlier), linked=len(saved.get("linked_outcomes", [])),
                          unconfirmed=len(saved.get("unconfirmed_outcomes", [])), characters=size)))


def measure(client, tasks, ids, group, phase, context, opening=""):
    print(json.dumps(dict(group=group, phase=phase, tool_size=len(context))))
    for n, task in enumerate(tasks):
        texts = [row[0] for row in task["choices"] + task["results"]]
        keys = [ids[t] for t in texts]
        kinds = [r[1] for r in task["results"]]
        expected = "mixed_outcomes" if kinds[0] != kinds[1] else "repeated_" + kinds[0]

        def correct(view):
            refs = view.get("sources", [])
            return (view.get("criterion_state") == expected
                    and [r["event_id"] for r in refs] == keys
                    and [r.get("choice") for r in refs[2:]] == [r["sequence"] for r in refs[:2]]
                    and [r.get("stance") for r in refs[2:]] == kinds)

        page = client.timeline(event_ids=keys, experiences=True)
        groups = page.get("decision_criteria", [])
        pairs = set()
        for record in groups:
            refs = record["sources"]
            by_seq = {r["sequence"]: r["event_id"] for r in refs}
            for r in refs:
                if r.get("mode") == "outcome":
                    pairs.add((by_seq.get(r["choice"]), r["event_id"], r["stance"]))
        links = sum((keys[i], keys[i + 2], kinds[i]) in pairs for i in range(2))
        hit = client.timeline(event_ids=keys[:1], experiences=True, experience_context=True)
        linked = hit.get("experience_context", {}).get("criterion", {})
        print(json.dumps(dict(task=group * 2 + n, phase=phase, expected=expected, links=links,
                              states=[r["criterion_state"] for r in groups],
                              full=len(groups) == 1 and correct(groups[0]), from_first=correct(linked),
                              all_quotes=all(t in context for t in texts), in_opening=any(t in opening for t in texts))))


def run(directory, tasks, group, arm):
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
            for stage in ("choices", "results"):
                review(client, directory, project, tasks, stage, arm)
            ids = {m["text"]: m["event_id"] for m in client.timeline(limit=60)["items"]}
            server = create_server(client, directory=directory)
            measure(client, tasks, ids, group, "after", call(server, "memory_decisions")["context"])
            transfer["fill"](client, project)
            opening = plugin.session_start({"session_id": "later", "cwd": os.getcwd()}, directory) or ""
            assert "integers" in opening
            context = call(server, "memory_decisions")["context"]
            measure(client, tasks, ids, group, "later", context, opening)
            first, other = [[r[0] for r in t["choices"] + t["results"]] for t in tasks]
            client.forget([ids[first[-1]]], kind="events", mode="erase_content",
                          expected_scope_generation=client.dashboard()["brain"]["scope_generation"])
            left = call(server, "memory_decisions")["context"]
            print(json.dumps(dict(group=group, erased=first[-1] not in left,
                                  withdrawn=all(t in context and t not in left for t in first),
                                  intact=all(t in context and t in left for t in other))))
    finally:
        desktop.stop(directory)


if __name__ == "__main__":
    os.environ.update(MEMBRAIN_SEMANTIC="0", MEMBRAIN_ACTIVITY_INFERENCE="0", PYTHON_DOTENV_DISABLED="1")
    arm = sys.argv[1]
    assert arm in ("prior", "separate", "compare")
    data = json.loads(Path(__file__).with_name("held.json").read_text(encoding="utf-8"))
    assert len(data) == 8
    for n in range(4):
        with tempfile.TemporaryDirectory(prefix="mb-result-probe-") as root:
            run(Path(root) / "brain", data[2 * n:2 * n + 2], n, arm)
