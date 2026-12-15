"""Two reviews of unrelated decisions. Run separately with each installed wheel.

The same scripted host supplies cues and full reports. Only a handout offering
criterion review receives the extra quotes and links. Never guess a missing root.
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

HINTS = {"recurring": "possible shared decision criterion across tasks",
         "exception": "with an explicit exception", "mixed": "mixed priorities across tasks"}


def emit(**values):
    print(json.dumps(values))


def review(client, directory, tasks, steps, ids, group, phase):
    rows = [(n, step, task[step]) for step in steps for n, task in enumerate(tasks)]
    messages = [row[0] for _, _, row in rows]
    # Reach the ordinary notice threshold without adding any extra choices.
    messages.extend(f"Can you count the vowels in example {phase} {i}?" for i in range(5 - len(rows)))
    for i, text in enumerate(messages):
        session = f"review-{phase}-{i}"
        host.prompt_context(directory, session, text, turn_id="turn", include_source=True)
        host.finish_turn(directory, session, "OK.", turn_id="turn")
    server = create_server(client, directory=directory)

    def call(**options):
        return asyncio.run(server.call_tool("memory_consolidate", options))[1]

    assert "memory_consolidate" in host.consolidation_notice(client)
    offer = call()
    assert [m["text"] for m in offer["messages"]] == messages
    capable = "experience.criterion" in offer["instructions"]
    roots = {m["id"] for m in offer.get("earlier", []) if m.get("criterion_root")}
    entries = []
    for (n, step, row), item in zip(rows, offer["messages"][:len(rows)], strict=True):
        _, purpose, action, value, mode, cue, reason, stance = row
        ids[n].append(item["id"])
        experience = dict(purpose=purpose, action=action, value=value, mode=mode)
        if capable and stance != "unrelated":
            if step == 0:
                experience["criterion"] = dict(quote=reason, stance=stance)
                roots.add(item["id"])
            elif ids[n][0] in roots:
                experience["criterion"] = dict(quote=reason, stance=stance, root=ids[n][0])
        entries.append(dict(id=item["id"], cues=[cue], experience=experience))
    saved = call(cues=entries)
    emit(group=group, phase=phase, indexed=saved.get("experiences_indexed"), root_count=len(roots),
         review_characters=sum(len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
                               for obj in (offer, {"cues": entries})))
    deadline = time.monotonic() + 90
    while True:
        status = client.dashboard()["status"]
        if not status["pending_jobs"] and not status.get("index_lag"):
            return
        if time.monotonic() >= deadline:
            raise TimeoutError("Indexing incomplete")
        time.sleep(0.2)


def measure(client, directory, tasks, ids, group, phase):
    events = {m["sequence"]: m["event_id"] for m in client.timeline(limit=100)["items"]}
    opening = plugin.session_start({"session_id": f"fresh-{phase}"}, directory) or ""
    emit(group=group, phase=phase, opening_characters=len(opening),
         opening_hints=sum(opening.count(marker) for marker in HINTS.values()))
    for n, task in enumerate(tasks):
        seen = task[:len(ids[n])]
        relevant = [(row, events[seq]) for row, seq in zip(seen, ids[n], strict=True) if row[-1] != "unrelated"]
        expected = {"exception": "exception", "counter": "mixed"}.get(seen[-1][-1], "recurring")
        originals = [row[0] for row, _ in relevant]
        keys = [event for _, event in relevant]
        all_ids = [events[seq] for seq in ids[n]]
        page = client.timeline(event_ids=all_ids, experiences=True)
        views = page.get("decision_criteria", [])
        view = views[0] if len(views) == 1 else {}
        one = client.timeline(event_ids=keys[:1], experiences=True, experience_context=True)
        expanded = one.get("experience_context", {}).get("criterion", {})

        def exact(result):
            return (result.get("criterion_state") == expected
                    and [s["event_id"] for s in result.get("sources", [])] == keys)

        # Query only a cue assigned to the first experience. No event ID is passed to recall.
        context = host.recall_context(client, task[0][5], current_conversation="fresh") or ""
        emit(task=2 * group + n, phase=phase, expected=expected, state=view.get("criterion_state"),
             full=exact(view), expanded=exact(expanded), direct=originals[0] in context,
             complete=all(text in context for text in originals),
             foreign=any(r[0] in context for t in tasks for r in t if r[0] not in originals),
             hint=HINTS[expected] in context, tentative="Current choice unconfirmed" in context,
             characters=len(context))


def run(directory, tasks, group):
    with socket.socket() as a, socket.socket() as b:
        a.bind(("127.0.0.1", 0))
        b.bind(("127.0.0.1", 0))
        api, db = a.getsockname()[1], b.getsockname()[1]
    local_profile.ensure_profile(directory, api_port=api, database_port=db, database_engine="embedded")
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            ids = [[] for _ in tasks]
            for phase, steps in (("before", [0, 1]), ("after", [2])):
                review(client, directory, tasks, steps, ids, group, phase)
                measure(client, directory, tasks, ids, group, phase)
    finally:
        desktop.stop(directory)


if __name__ == "__main__":
    os.environ.update(MEMBRAIN_SEMANTIC="0", MEMBRAIN_ACTIVITY_INFERENCE="0", PYTHON_DOTENV_DISABLED="1")
    data = json.loads(Path(__file__).with_name("blind.json").read_text(encoding="utf-8"))
    assert len(data) == 8 and all(len(task) == 3 for task in data)
    for i in range(4):
        with tempfile.TemporaryDirectory(prefix="mb-infer-probe-") as root:
            run(Path(root) / "brain", data[2 * i:2 * i + 2], i)
