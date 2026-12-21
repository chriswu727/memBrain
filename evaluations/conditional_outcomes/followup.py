"""A second, independent set of streams after the conflicting observation."""
import json
import os
import runpy
import socket
import tempfile
from pathlib import Path

from membrain import desktop, host, local_profile, workspace
from membrain.mcp_server import create_server

base = runpy.run_path(str(Path(__file__).with_name("probe.py")))
call, packet, measure = (base[k] for k in ("call", "packet", "measure"))
# First direction and subsequent direction cover both recoveries and reversals.
CASES = [
    ("airport scanners", "机场扫描仪", True, True),
    ("weather buoys", "ocean monitors", False, False),
    ("library gates", "portiques de bibliothèque", True, False),
    ("hotel locks", "酒店门锁", False, True),
]
TASKS = ["backing up counts", "transmitting statistics", "storing changes", "uploading events"]
LEVELS = [2, 4, 7, 8]


def run(directory, index, current, alias, initial, later):
    with socket.socket() as a, socket.socket() as b:
        a.bind(("127.0.0.1", 0))
        b.bind(("127.0.0.1", 0))
        api, db = a.getsockname()[1], b.getsockname()[1]
    project = workspace.label(os.getcwd())
    local_profile.ensure_profile(directory, api_port=api, database_port=db, database_engine="embedded")
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            choice = root = anchor = None
            for stage, i in enumerate([0, 1, 0, 2, 3]):
                server = create_server(client, directory=directory)
                form = [initial, initial, not initial, later, later][stage]
                sizes = measure(packet(660000 + 10 * index + stage, form), LEVELS[i])
                kind = "benefit" if sizes[1] < sizes[0] else "cost"
                value = f"column packing level {LEVELS[i]}"
                condition = alias if stage in (1, 3) else current
                verb = "decreased" if kind == "benefit" else "increased"
                text = f"With {condition} the archive size {verb}."
                rows = [text] if stage == 2 else [f"I used {value} for {TASKS[i]}.", text]
                for turn, message in enumerate(rows):
                    session = f"session-{stage}"
                    host.prompt_context(directory, session, message, turn_id=str(turn), workspace=project)
                    host.finish_turn(directory, session, "OK.", turn_id=str(turn), workspace=project)
                page = call(server, "memory_consolidate")
                ids = [m["id"] for m in page["messages"]]
                assert len(ids) == len(rows)
                if stage:
                    first = next(r for r in page["earlier"] if r.get("outcome_root"))
                    assert first["id"] == root and first["conditions"][0]["root"] == anchor
                entries = []
                if stage != 2:
                    choice = ids[0]
                    fields = dict(value=value, purpose=TASKS[i], action="used", mode="use")
                    entries.append(dict(id=choice, cues=["data layout"], experience=fields))
                else:
                    choice = root
                clause = {"quote": condition}
                if stage:
                    clause["same_as"] = anchor
                else:
                    root, anchor = choice, ids[-1]
                claim = dict(choice=choice, kind=kind, quote=text, condition=clause)
                if choice != root:
                    claim["compare_to"] = root
                entries.append(dict(id=ids[-1], cues=["archive size"], experience={"outcome": claim}))
                saved = call(server, "memory_consolidate", cues=entries)
                assert saved["linked_outcomes"] == [ids[-1]]
                context = call(create_server(client, directory=directory), "memory_decisions")["context"]
                assert "No complete" not in context
                if stage < 4:
                    continue
                # No general permission to discard exceptions. All prior originals are still visible.
                assert all(t in context for t in TASKS)
                direction = base["work"]["advice"](context, current)
                for stance in ("cost", "benefit"):
                    if f"S1: recent {stance} after conflicting results" in context:
                        direction = int(stance == "benefit")
                for stress in (False, True):
                    for trial in range(6):
                        seed = 770000 + 100 * index + 10 * int(stress) + trial
                        sizes = measure(packet(seed, not later if stress else later))
                        print(json.dumps(dict(case=index, stress=stress, seed=seed, choice=direction,
                                              sizes=sizes, correct=sizes[direction or 0] == min(sizes))))
    finally:
        desktop.stop(directory)


if __name__ == "__main__":
    os.environ.update(MEMBRAIN_SEMANTIC="0", MEMBRAIN_ACTIVITY_INFERENCE="0", PYTHON_DOTENV_DISABLED="1")
    for i, case in enumerate(CASES):
        with tempfile.TemporaryDirectory(prefix="mb-revise-") as temp:
            run(Path(temp) / "brain", i, *case)
