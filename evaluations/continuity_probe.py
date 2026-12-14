"""Compare installed [embedded] wheels on the same synthetic histories.

Each history has six [message, purpose, action, value, mode, cue] rows.
A scripted host supplies the same judgments in six independent MCP reviews.
This measures evidence recovery and evolution without invoking a model.

With --linked, compare each new report directly to the first original if offered.
The first two histories describe returns, the third ends in a conflict and the
fourth has a stop for a different task. The host withholds only that stop link.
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


def review(directory, client, step, rows, roots=()):
    for n, (text, *_) in enumerate(rows):
        session = f"history-{n}-step-{step}"
        host.prompt_context(directory, session, text, turn_id="turn", include_source=True)
        host.finish_turn(directory, session, "OK.", turn_id="turn")
    server = create_server(client, directory=directory)

    def call(**kwargs):
        return asyncio.run(server.call_tool("memory_consolidate", kwargs))[1]

    batch = call()
    messages = batch["messages"]
    prior = [*batch.get("earlier", []), *batch.get("anchors", [])]
    offered = {row["text"]: row["id"] for row in prior}
    if [m["text"] for m in messages] != [row[0] for row in rows]:
        raise RuntimeError(f"Cannot align scripted quotes with batch {step}")
    entries = []
    for n, (message, row) in enumerate(zip(messages, rows, strict=True)):
        _, purpose, action, value, mode, cue = row
        report = dict(purpose=purpose, action=action, value=value, mode=mode)
        if roots and step > 1 and (n, step) != (3, 4) and roots[n] in offered:
            report["same_purpose_as"] = offered[roots[n]]
        entries.append(dict(id=message["id"], cues=[cue], experience=report))
    metrics = {
        "handout_characters": len(json.dumps(batch, ensure_ascii=False, separators=(",", ":")))
    }
    if roots:
        metrics.update(
            link_requests=sum("same_purpose_as" in item["experience"] for item in entries),
            prior_characters=sum(len(row["text"]) for row in prior),
        )
    saved = call(cues=entries)
    emit(
        batch=step,
        submitted=len(entries),
        indexed=saved["indexed"],
        reviewed=saved["experiences_indexed"],
        **metrics,
    )
    return [message["id"] for message in messages]


def measure(client, histories, sequences, linked=False):
    items = client.timeline(max_characters=200_000, limit=1000)["items"]
    by_sequence = {m["sequence"]: m["event_id"] for m in items}
    all_texts = Counter(row[0] for history in histories for row in history)
    for n, history in enumerate(histories):
        ids = [by_sequence[batch[n]] for batch in sequences]
        page = client.timeline(event_ids=ids, experiences=True)
        readings = list(page.get("experience_histories", []))
        if linked:
            readings.extend(page.get("experience_comparisons", []))
        emit(
            history=n + 1,
            full=[
                dict(
                    state=h.get("state", h.get("possible_state")),
                    conversations=h.get("conversations"),
                    resumed=h.get("resumed", False),
                    return_evidence=h.get("return_evidence"),
                    modes=[ref["mode"] for ref in h["sources"]],
                    **(
                        {
                            "possible_state": h.get("possible_state"),
                            "reviewed_by_host": h.get("reviewed_by_host"),
                        }
                        if linked
                        else {}
                    ),
                )
                for h in readings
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
                tentative_return=RETURN in context
                and "Current choice unconfirmed" in context
                and (not linked or "If the purposes match" in context),
                **(
                    {
                        "return_shown": RETURN in context,
                        "conditional": "If the purposes match" in context,
                    }
                    if linked
                    else {}
                ),
            )


def run(directory, histories, linked=False):
    roots = [history[0][0] for history in histories] if linked else ()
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
                review(directory, client, step, rows, roots)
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
            measure(client, histories, batches, linked)
    finally:
        desktop.stop(directory)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument(
        "--linked", action="store_true", help="Request direct links to offered first reports"
    )
    args = parser.parse_args()
    histories = json.loads(args.dataset.read_text(encoding="utf-8-sig"))
    if args.linked and (len(histories) != 4 or len({h[0][0] for h in histories if h}) != 4):
        parser.error("Linked mode requires four histories with distinct first reports")
    if not histories or any(len(history) != 6 for history in histories):
        parser.error("Provide a list of six-report histories")
    os.environ.update(
        MEMBRAIN_SEMANTIC="0", MEMBRAIN_ACTIVITY_INFERENCE="0", PYTHON_DOTENV_DISABLED="1"
    )
    with tempfile.TemporaryDirectory(prefix="mb-continuity-") as root:
        run(Path(root) / "brain", histories, args.linked)
