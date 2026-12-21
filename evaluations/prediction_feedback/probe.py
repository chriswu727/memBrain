"""Sequential installed-plugin comparison. The next result is generated after each decision."""
import heapq
import json
import os
import random
import runpy
import socket
import sys
import tempfile
import time
from pathlib import Path

from membrain import desktop, host, local_profile, workspace
from membrain.mcp_server import create_server

HERE = Path(__file__).resolve().parent
SPEC = json.loads((HERE / "streams.json").read_text())
call = runpy.run_path(str(HERE.parent / "transfer" / "probe.py"))["call"]
TASKS = ["rating bids", "listing flights", "finding hotels", "selecting jobs",
         "sorting lots", "scoring teams", "ranking stores", "choosing seats"]
FIELDS = ["a bid heap", "an air heap", "a room heap", "a job heap",
          "a lot heap", "a team heap", "a shop heap", "a seat heap"]


def measure(seed, n, shuffled):
    """Find the same lowest five percent. Count ordering comparisons, not wall time."""
    class Key(int):
        def __lt__(self, other):
            nonlocal count
            count += 1
            return int.__lt__(self, other)

    keys = list(map(Key, range(n)))
    if shuffled:
        random.Random(seed).shuffle(keys)
    k = n // 20
    count = 0
    baseline = sorted(keys)[:k]
    normal = count
    count = 0
    selected = heapq.nsmallest(k, keys)
    assert selected == baseline
    return [normal, count]


def turn(directory, session, text):
    project = workspace.label(os.getcwd())
    context = host.prompt_context(directory, session, text, turn_id="1", workspace=project, include_source=True)
    host.finish_turn(directory, session, "OK.", turn_id="1", workspace=project)
    return context


def review(server, directory, index, root, actual, ticket):
    task, value = TASKS[index], FIELDS[index]
    kind = "benefit" if actual[1] < actual[0] else "cost"
    effect = "fell" if kind == "benefit" else "rose"
    report = f"At work comparisons {effect} by {abs(actual[0] - actual[1])}."
    turn(directory, f"task-{index}", f"I used {value} for {task}.")
    turn(directory, f"report-{index}", report)
    page = call(server, "memory_consolidate")
    a, b = page["messages"][-2:]
    assert b["text"] == report
    fields = dict(value=value, purpose=task, action="used", mode="use")
    claim = dict(choice=a["id"], kind=kind, quote=report, condition=dict(quote="At work"))
    if root:
        claim["compare_to"] = root[0]
        claim["condition"]["same_as"] = root[1]
    entries = [dict(id=m["id"], cues=[]) for m in page["messages"][:-2]]
    entries += [dict(id=a["id"], cues=["ranking"], experience=fields),
                dict(id=b["id"], cues=["ranking"], experience=dict(outcome=claim))]
    if ticket:
        entries[-1]["prediction"] = ticket
    receipt = call(server, "memory_consolidate", cues=entries)
    assert receipt["linked_outcomes"] == [b["id"]], receipt
    if ticket:
        assert receipt["linked_predictions"] == [b["id"]], receipt
    return root or (a["id"], b["id"])


def choose(server, directory, index, track, sample):
    context = turn(directory, f"question-{index}", f"Which method for {TASKS[index]}?")
    started = time.perf_counter()
    page = call(server, "memory_decisions")
    record = dict(chars=len(json.dumps(page, ensure_ascii=False, separators=(",", ":"))),
                  action="fallback", plan="fallback", choice=0, calls=1, basis="none")
    ticket = None
    if page.get("checks"):
        check, = page["checks"]
        request = dict(ref=check["ref"], fit="match", stakes="routine")
        if track:
            request["recording_capture"] = json.JSONDecoder().raw_decode(context.split("recording_capture=", 1)[1])[0]
        plan = call(server, "memory_decisions", check=request)
        record.update(basis=check["basis"], plan=plan["action"], calls=2)
        if plan["action"] == "verify":
            pairs = [dict(trial=i, baseline=a, option=b) for i, (a, b) in enumerate(sample(), 1)]
            request["observation"] = dict(goal="minimize", margin=0, pairs=pairs)
            plan = call(server, "memory_decisions", check=request)
            record["calls"] += 1
        ticket = plan.get("prediction")
        if track and "direction" in plan:
            assert ticket
        record.update(action=plan["action"], choice=int(plan.get("direction") == "benefit"))
    record["ms"] = round(1000 * (time.perf_counter() - started), 3)
    return record, ticket


def run(directory, profile, name, initial, targets, pilots, track):
    with socket.socket() as a, socket.socket() as b:
        a.bind(("127.0.0.1", 0))
        b.bind(("127.0.0.1", 0))
        api, db = a.getsockname()[1], b.getsockname()[1]
    local_profile.ensure_profile(directory, api_port=api, database_port=db, database_engine="embedded")
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            seed = SPEC["seed"] + 1000 * profile
            root = None
            for i in (0, 1):
                previous = measure(seed + i, SPEC["history"], initial)
                root = review(create_server(client, directory=directory), directory, i, root, previous, None)
            last = int(previous[1] < previous[0])
            for j, (state, proxy) in enumerate(zip(targets, pilots, strict=True)):
                server = create_server(client, directory=directory)
                offset = seed + (j + 1) * 10
                trials = []

                def sample():
                    if not trials:
                        for k, size in enumerate(SPEC["pilots"]):
                            trials.append(measure(offset + k, size, initial ^ (proxy == "1")))
                    return trials

                decision, ticket = choose(server, directory, j + 2, track, sample)
                # Both target executions are available as post-decision audit feedback in both arms.
                target = measure(offset + 2, SPEC["rows"], initial ^ (state == "1"))
                review(server, directory, j + 2, root, target, ticket)
                print(json.dumps(dict(profile=profile, stream=name, step=j, target=target, last=last,
                                      pilots=sample(), linked=bool(ticket), **decision)))
                last = int(target[1] < target[0])
    finally:
        desktop.stop(directory)


if __name__ == "__main__":
    os.environ.update(MEMBRAIN_SEMANTIC="0", MEMBRAIN_ACTIVITY_INFERENCE="0", PYTHON_DOTENV_DISABLED="1")
    for n, (name, targets, pilots) in enumerate(SPEC["streams"]):
        for start in (False, True):
            with tempfile.TemporaryDirectory(prefix="mb-loop-") as tmp:
                run(Path(tmp) / "brain", 2*n + int(start), name, start, targets, pilots, "--track" in sys.argv)
