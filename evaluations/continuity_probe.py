"""Compare installed [embedded] wheels on the same synthetic histories.

Each history has six [message, purpose, action, value, mode, cue] rows.
A scripted host supplies the same judgments in six independent MCP reviews.
This measures evidence recovery and evolution without invoking a model.
"""

import argparse
import asyncio
import json
import os
import socket
import tempfile
import time
from collections import Counter
from pathlib import Path

from membrain import desktop, host, local_profile, plugin
from membrain.mcp_server import create_server

RETURN = "return to an earlier choice"


def emit(**fields):
    print(json.dumps(fields, separators=(",", ":")), flush=True)


def review(directory, client, step, rows):
    for n, (text, *_) in enumerate(rows):
        session = f"history-{n}-step-{step}"
        host.prompt_context(directory, session, text, turn_id="turn", include_source=True)
        host.finish_turn(directory, session, "OK.", turn_id="turn")
    server = create_server(client, directory=directory)

    def call(**kwargs):
        return asyncio.run(server.call_tool("memory_consolidate", kwargs))[1]

    messages = call()["messages"]
    if [m["text"] for m in messages] != [row[0] for row in rows]:
        raise RuntimeError(f"Cannot align scripted quotes with batch {step}")
    entries = []
    for message, (_, purpose, action, value, mode, cue) in zip(messages, rows, strict=True):
        report = dict(purpose=purpose, action=action, value=value, mode=mode)
        entries.append(dict(id=message["id"], cues=[cue], experience=report))
    saved = call(cues=entries)
    emit(
        batch=step,
        submitted=len(entries),
        indexed=saved["indexed"],
        reviewed=saved["experiences_indexed"],
    )
    return [message["id"] for message in messages]


def measure(client, histories, sequences):
    items = client.timeline(max_characters=200_000, limit=1000)["items"]
    by_sequence = {m["sequence"]: m["event_id"] for m in items}
    all_texts = Counter(row[0] for history in histories for row in history)
    for n, history in enumerate(histories):
        ids = [by_sequence[batch[n]] for batch in sequences]
        page = client.timeline(event_ids=ids, experiences=True)
        emit(
            history=n + 1,
            full=[
                dict(
                    state=h["state"],
                    conversations=h["conversations"],
                    resumed=h.get("resumed", False),
                    return_evidence=h.get("return_evidence"),
                    modes=[ref["mode"] for ref in h["sources"]],
                )
                for h in page.get("experience_histories", [])
            ],
        )
        own = Counter(row[0] for row in history)
        for step, (text, *_, cue) in enumerate(history, 1):
            context = host.recall_context(client, cue, current_conversation="fresh") or ""
            shown = Counter({t: context.count(t) for t in all_texts})
            emit(
                history=n + 1,
                query=step,
                originals=(shown & own).total(),
                direct=text in context,
                foreign=(shown & (all_texts - own)).total(),
                characters=len(context),
                tentative_return=RETURN in context and "Current choice unconfirmed" in context,
            )


def run(directory, histories):
    with socket.socket() as a, socket.socket() as b:
        a.bind(("127.0.0.1", 0))
        b.bind(("127.0.0.1", 0))
        api, database = a.getsockname()[1], b.getsockname()[1]
    local_profile.ensure_profile(
        directory, api_port=api, database_port=database, database_engine="embedded"
    )
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            batches = [
                review(directory, client, step, rows)
                for step, rows in enumerate(zip(*histories, strict=True), 1)
            ]
            deadline = time.monotonic() + 90
            while True:
                status = client.dashboard()["status"]
                if not status["pending_jobs"] and not status.get("index_lag"):
                    break
                if time.monotonic() >= deadline:
                    raise TimeoutError("Indexing did not finish within 90 seconds")
                time.sleep(0.2)
            opening = plugin.session_start({"session_id": "next"}, directory) or ""
            emit(handoff_returns=opening.count(RETURN))
            measure(client, histories, batches)
    finally:
        desktop.stop(directory)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    histories = json.loads(parser.parse_args().dataset.read_text(encoding="utf-8-sig"))
    if not histories or any(len(history) != 6 for history in histories):
        parser.error("Provide a list of six-report histories")
    os.environ.update(
        MEMBRAIN_SEMANTIC="0", MEMBRAIN_ACTIVITY_INFERENCE="0", PYTHON_DOTENV_DISABLED="1"
    )
    with tempfile.TemporaryDirectory(prefix="mb-continuity-") as root:
        run(Path(root) / "brain", histories)
