"""Compare actual query plans on new workloads through an installed plugin. No model calls."""
import json
import os
import random
import runpy
import socket
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

from membrain import desktop, host, local_profile, workspace
from membrain.mcp_server import create_server

HERE = Path(__file__).resolve().parent
call = runpy.run_path(str(HERE.parent / "transfer" / "probe.py"))["call"]
WORKLOAD = sys.argv[1]
SENSOR = WORKLOAD == "sensor"
USE_ENV = SENSOR and "--environment" in sys.argv
SPEC = json.loads((HERE / ("sensor.json" if SENSOR else "fixtures.json")).read_text())
SQL = {
    "sum": "SELECT sum(v) FROM events {} WHERE k < ?",
    "ordered": "SELECT v FROM events {} WHERE k < ? ORDER BY rowid",
}.get(WORKLOAD)
FIELDS = ["a zone index", "a shelf index", "a time index", "a group index"]
TASKS = ["finding rentals", "counting tools", "tracking deliveries", "sorting tickets"]


def query(seed, n, sparse):
    rng = random.Random(seed)
    cutoff = rng.randint(8, 22) if sparse else rng.randint(85, 98)
    db = sqlite3.connect(":memory:", cached_statements=0)
    try:
        db.execute("CREATE TABLE events (k INTEGER, v INTEGER)")
        db.executemany("INSERT INTO events VALUES (?, ?)",
                       ((rng.randrange(100), rng.randrange(500)) for _ in range(n)))
        db.execute("CREATE INDEX by_key ON events(k)")
        steps, answers = [], []

        def tick():
            steps[-1] += 1
            return 0

        for hint in ("NOT INDEXED", "INDEXED BY by_key"):
            steps.append(0)
            db.set_progress_handler(tick, 1)
            answers.append(db.execute(SQL.format(hint), (cutoff,)).fetchall())
            db.set_progress_handler(None, 0)
        assert answers[0] == answers[1]
        return steps
    finally:
        db.close()


if SENSOR:
    sensor = runpy.run_path(str(HERE / "sensor.py"))
    measure, interval = sensor["measure"], sensor["interval"]
    FIELDS = ["a run encoder", "a burst counter", "a transition codec", "a run packer"]
    TASKS = ["logging motion", "saving clicks", "storing arrivals", "tracking occupancy"]
    OPTION, METRIC, UNIT = "run storage", "space", "bytes"
else:
    measure = query
    OPTION, METRIC, UNIT = "index", "query work", "steps"


def seed_history(directory, server, name, history, seed):
    rows = []
    for i, sign in enumerate(history):
        normal, indexed = measure(seed + i, SPEC["history"], sign == "+")
        verb, kind = ("reduced", "benefit") if indexed < normal else ("increased", "cost")
        rows.append((f"I used {FIELDS[i]} for {TASKS[i]}.", None))
        setting = f"At the {name}"
        if SENSOR:
            setting += f" sampling every {interval(seed+i, sign == '+')} ms"
        rows.append((f"{setting} the {OPTION} {verb} {METRIC} by {abs(normal-indexed)} {UNIT}.", kind))
    for n, (text, _) in enumerate(rows):
        session = f"past-{n}"
        host.prompt_context(directory, session, text, turn_id="1", workspace=workspace.label(os.getcwd()))
        host.finish_turn(directory, session, "OK.", turn_id="1", workspace=workspace.label(os.getcwd()))
    offer = call(server, "memory_consolidate")
    entries = []
    first, anchor = [m["id"] for m in offer["messages"][:2]]
    for n, ((text, kind), m) in enumerate(zip(rows, offer["messages"], strict=True)):
        assert text == m["text"]
        if kind:
            condition = {"quote": f"At the {name}"}
            claim = dict(choice=entries[-1]["id"], kind=kind, quote=text, condition=condition)
            if n > 1:
                condition["same_as"] = anchor
                claim["compare_to"] = first
            fields = {"outcome": claim}
        else:
            fields = dict(value=FIELDS[n//2], purpose=TASKS[n//2], action="used", mode="use")
        entries.append(dict(id=m["id"], cues=[METRIC], experience=fields))
    saved = call(server, "memory_consolidate", cues=entries)
    assert len(saved["linked_outcomes"]) == len(history) and not saved["unconfirmed_outcomes"]


def timed(server, **kwargs):
    start = time.perf_counter()
    page = call(server, "memory_decisions", **kwargs)
    return page, round(1000 * (time.perf_counter() - start), 3)


def decide(server, fit, pilot, environment, conditions):
    page, elapsed = timed(server)
    context = page["context"]
    assert "No complete" not in context
    record = dict(read_ms=elapsed, chars=len(json.dumps(page, ensure_ascii=False, separators=(",", ":"))))
    if "checks" not in page:
        # Previous text-only guide. Apply an available direction or fall back to scanning.
        for kind in ("cost", "benefit"):
            if f"S1: recurring {kind}" in context or f"S1: recent {kind} after conflicting" in context:
                return dict(record, action="historical", choice=int(kind == "benefit"),
                            recurring=f"S1: recurring {kind}" in context)
        return dict(record, action="fallback", choice=0)
    check, = page["checks"]
    request = dict(ref=check["ref"], fit=fit, stakes="routine")
    if environment:
        request["environment"] = environment
    plan, record["plan_ms"] = timed(server, check=request)
    record.update(confidence=check["confidence"], plan=plan["action"])
    if plan["action"] == "verify":
        pairs = [dict(trial=i, baseline=a, option=b) for i, (a, b) in enumerate(pilot(), 1)]
        if environment:
            for pair, reading in zip(pairs, conditions, strict=True):
                pair["condition"] = reading
        request["observation"] = dict(goal="minimize", margin=SPEC["margin"], pairs=pairs)
        plan, record["verify_ms"] = timed(server, check=request)
    return dict(record, shift=plan.get("environment_shift", False), action=plan["action"], reason=plan["reason"],
                contrary=plan.get("contradicts_history", False), choice=int(plan.get("direction") == "benefit"))


def run(directory, i, name, history):
    with socket.socket() as a, socket.socket() as b:
        a.bind(("127.0.0.1", 0))
        b.bind(("127.0.0.1", 0))
        api, db = a.getsockname()[1], b.getsockname()[1]
    local_profile.ensure_profile(directory, api_port=api, database_port=db, database_engine="embedded")
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            seed = (SPEC["seed"] if SENSOR else SPEC["seed"][WORKLOAD]) + 1000 * i
            seed_history(directory, create_server(client, directory=directory), name, history, seed)
            server = create_server(client, directory=directory)
            typical = history[min(1, len(history)-1)] == "+"
            for j, (scenario, fit, pattern) in enumerate(SPEC["scenarios"]):
                start = seed + 10 * (j + 1)
                samples = []

                def pilot():
                    if not samples:
                        for k, size in enumerate(SPEC["pilots"]):
                            samples.append(measure(start + k, size, typical == (pattern[k] == "=")))
                    return samples

                environment, conditions = None, []
                current = typical == (pattern[2] == "=")
                if USE_ENV:
                    conditions = [interval(start + k, typical == (pattern[k] == "=")) for k in range(2)]
                    environment = dict(previous=[interval(seed + n, s == "+") for n, s in enumerate(history)],
                                       current=interval(start + 2, current), tolerance=SPEC["tolerance"])
                decision = decide(server, fit, pilot, environment, conditions)
                args = (start + 2, SPEC["target"], current)
                target = measure(*args, noise=scenario == "hidden noise") if SENSOR else measure(*args)
                # Unused pilots are generated only after the decision for the other controls.
                print(json.dumps(dict(workload=WORKLOAD, profile=name, trial=j, scenario=scenario, fit=fit,
                                      pilots=pilot(), target=target, **decision)))
    finally:
        desktop.stop(directory)


if __name__ == "__main__":
    os.environ.update(MEMBRAIN_SEMANTIC="0", MEMBRAIN_ACTIVITY_INFERENCE="0", PYTHON_DOTENV_DISABLED="1")
    for i, (name, history) in enumerate(SPEC["profiles"]):
        with tempfile.TemporaryDirectory(prefix="mb-check-") as tmp:
            run(Path(tmp) / "brain", i, name, history)
