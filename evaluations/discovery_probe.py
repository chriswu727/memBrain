"""Compare one ordinary review with crowded later reviews on installed plugin wheels.

Each independent task has three conversations (use, switch, stop). A scripted host
knows which reports belong together. It must use only the ids and operations it
actually receives. No expected state or stored links are passed to the service.
"""
import argparse
import asyncio
import json
import os
import socket
import tempfile
from pathlib import Path

from membrain import desktop, host, local_profile
from membrain.mcp_server import create_server


def reviews(packed):
    if packed:
        yield [(task, step) for step in range(3) for task in range(10)]
    else:
        yield [(task, 0) for task in range(10)]
        for step, order in ((1, reversed(range(5))), (2, range(5))):
            for pair in order:
                yield [(2 * pair + side, step) for side in range(2)]


def review(client, directory, histories, batch, sequences, packed):
    server = create_server(client, directory=directory)

    def call(**options):
        return asyncio.run(server.call_tool("memory_consolidate", options))[1]

    rows = [histories[task][step] for task, step in batch]
    texts = [row[0] for row in rows]
    while len(texts) < 5:
        texts.append(f"Please show me page {len(texts)}.")
    for i, text in enumerate(texts):
        session = f"review-{len(sequences)}-message-{i}"
        host.prompt_context(directory, session, text, turn_id="turn", include_source=True)
        host.finish_turn(directory, session, "OK.", turn_id="turn")
    assert "memory_consolidate" in host.consolidation_notice(client)
    offer = call()
    assert [m["text"] for m in offer["messages"]] == texts
    prior = [*offer.get("earlier", []), *offer.get("anchors", [])]
    assert len(prior) <= 4 and sum(len(row["text"]) for row in prior) <= 1200
    available = {row["text"]: row["id"] for row in prior}
    for key, msg in zip(batch, offer["messages"][:len(rows)], strict=True):
        sequences[key] = msg["id"]
    entries = []
    exposed = []
    for (task, step), (_, purpose, action, value, mode, cue) in zip(batch, rows, strict=True):
        report = dict(purpose=purpose, action=action, value=value, mode=mode)
        if packed:
            if '"same_task"' in offer["instructions"]:
                if step == 0:
                    report["same_task"] = [sequences[task, k] for k in (1, 2)]
            elif step == 2:
                # The legacy host can pair the most recent switch and stop.
                report["same_purpose_as"] = sequences[task, 1]
        elif step:
            exposed.append(histories[task][0][0] in available)
            for earlier in range(step):
                original = histories[task][earlier][0]
                if original in available:
                    report["same_purpose_as"] = available[original]
                    break
        entries.append(dict(id=sequences[task, step], cues=[cue], experience=report))
    result = call(cues=entries)
    assert result["remaining"] == 0
    print(json.dumps(dict(reviewed=result["experiences_indexed"], offered=len(prior),
                          first_original=exposed, step=batch[0][1],
                          characters=len(json.dumps(offer, ensure_ascii=False, separators=(",", ":"))))))


def measure(client, sequences):
    timeline = client.timeline(limit=200, max_characters=200_000)
    events = {item["sequence"]: item["event_id"] for item in timeline["items"]}
    for task in range(10):
        ids = [events[sequences[task, k]] for k in range(3)]
        changes = client.timeline(event_ids=ids, experiences=True).get("experience_comparisons", [])
        for change in changes:
            assert all(ref["event_id"] in ids for ref in change["sources"])
        complete = any(stopped(change, ids) for change in changes)
        hits = []
        for event in ids:
            page = client.timeline(event_ids=[event], experiences=True, experience_context=True)
            context = page.get("experience_context", {})
            change = context.get("comparison", {})
            hits.append(stopped(change, ids) and len(context["originals"]) == 2)
        print(json.dumps(dict(task=task, complete=complete, single_hit=hits,
                              states=[change["possible_state"] for change in changes])))


def stopped(change, ids):
    return (change.get("possible_state") == "stopped" and change.get("reviewed_by_host") is True
            and [ref["event_id"] for ref in change["sources"]] == ids)


def run(histories, directory, packed):
    with socket.socket() as a, socket.socket() as b:
        a.bind(("127.0.0.1", 0))
        b.bind(("127.0.0.1", 0))
        api, db = a.getsockname()[1], b.getsockname()[1]
    local_profile.ensure_profile(directory, api_port=api, database_port=db, database_engine="embedded")
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            sequences = {}
            for batch in reviews(packed):
                review(client, directory, histories, batch, sequences, packed)
            measure(client, sequences)
    finally:
        desktop.stop(directory)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--packed", action="store_true")
    args = parser.parse_args()
    histories = json.loads(args.dataset.read_text(encoding="utf-8-sig"))
    assert len(histories) == 10 and all(len(group) == 3 for group in histories)
    os.environ.update(MEMBRAIN_SEMANTIC="0", MEMBRAIN_ACTIVITY_INFERENCE="0", PYTHON_DOTENV_DISABLED="1")
    with tempfile.TemporaryDirectory(prefix="mb-discovery-probe-") as root:
        run(histories, Path(root) / "brain", args.packed)
