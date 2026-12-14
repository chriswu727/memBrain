"""Run with each installed [embedded] wheel. No model or subscription is used.

Fixed host judgments, disjoint cues, two independent batches per cohort. A link is
requested only if the tool actually shows the old source to the reviewing host.
This measures availability of evidence, including both directions of recall.
"""

import argparse
import asyncio
import json
import os
import socket
import tempfile
import time
from pathlib import Path

from membrain import desktop, host, local_profile, plugin
from membrain.mcp_server import create_server


# Originals, then two sets of purpose/value/action quotes, two cues and the scripted decision.
def review(directory, client, cases, start, part):
    cohort = cases[start : start + 3]
    texts = [case[part] for case in cohort] + ["Thank you.", "OK, thanks."]
    for n, text in enumerate(texts):
        session = f"cohort-{start}-{part}-{n}"
        host.prompt_context(directory, session, text, turn_id="turn", include_source=True)
        host.finish_turn(directory, session, "OK.", turn_id="turn")
    assert "memory_consolidate" in plugin.session_start(
        {"session_id": f"review-{start}-{part}"}, directory
    )
    server = create_server(client, directory=directory)

    def call(**kwargs):
        return asyncio.run(server.call_tool("memory_consolidate", kwargs))[1]

    batch = call()
    assert [m["text"] for m in batch["messages"]] == texts
    earlier = {m["text"]: m["id"] for m in batch.get("earlier", [])}
    entries = []
    for row, message in zip(cohort, batch["messages"][:3], strict=True):
        if part:
            report = dict(purpose=row[5], value=row[6], action=row[7], mode="switch")
            if row[10] and row[0] in earlier:
                report["same_purpose_as"] = earlier[row[0]]
        else:
            report = dict(purpose=row[2], value=row[3], action=row[4], mode="use")
        entries.append(dict(id=message["id"], cues=[row[8 + part]], experience=report))
    saved = call(cues=entries)
    print(
        json.dumps(
            dict(
                review=[start, part],
                indexed=saved["indexed"],
                reviewed=saved["experiences_indexed"],
                earlier=len(earlier),
                earlier_characters=sum(map(len, earlier)),
                link_requests=sum("same_purpose_as" in e["experience"] for e in entries),
            )
        )
    )


def run(directory, cases):
    with socket.socket() as a, socket.socket() as b:
        a.bind(("127.0.0.1", 0))
        b.bind(("127.0.0.1", 0))
        api, database = a.getsockname()[1], b.getsockname()[1]
    local_profile.ensure_profile(
        directory, api_port=api, database_port=database, database_engine="embedded"
    )
    host.start(directory)
    with host.ready_client(directory) as client:
        for start in (0, 3):
            for part in (0, 1):
                review(directory, client, cases, start, part)
        deadline = time.monotonic() + 90
        while True:
            status = client.dashboard()["status"]
            if not status["pending_jobs"] and not status.get("index_lag"):
                break
            assert time.monotonic() < deadline
            time.sleep(0.2)
        opening = plugin.session_start({"session_id": "next"}, directory)
        print(json.dumps({"handoff_switches": opening.count("suggest a switch")}))
        for i, row in enumerate(cases):
            for direction, query in enumerate(row[8:10]):
                context = host.recall_context(client, query, current_conversation="later") or ""
                print(
                    json.dumps(
                        dict(
                            case=i + 1,
                            direction=direction,
                            related=row[10],
                            originals=[t in context for t in row[:2]],
                            switch="a switch" in context
                            and "Current choice unconfirmed" in context,
                            other_originals=sum(
                                t in context
                                for j, case in enumerate(cases)
                                if i != j
                                for t in case[:2]
                            ),
                            characters=len(context),
                        )
                    )
                )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", choices=("initial", "held_out", "fresh"))
    path = Path(__file__).with_name("cross_batch") / (parser.parse_args().dataset + ".json")
    os.environ.update(
        MEMBRAIN_SEMANTIC="0", MEMBRAIN_ACTIVITY_INFERENCE="0", PYTHON_DOTENV_DISABLED="1"
    )
    with tempfile.TemporaryDirectory(prefix="mb-cross-batch-") as temporary:
        directory = Path(temporary) / "brain"
        try:
            run(directory, json.loads(path.read_text(encoding="utf-8")))
        finally:
            desktop.stop(directory)
