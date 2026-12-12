"""Compare two note readers on identical synthetic brains in disposable PostgreSQL.

From a checkout, run .venv/bin/python -B /scratch/compare.py cases.json result.json.
Archive src/membrain, migrations and architecture/memory-contract.schema.json under
/scratch/baseline first. Only the source paths differ between the persistent readers.
The first pass is per case, not a cold server startup. No grading or model calls.
"""
import json
import math
import os
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, closing
from functools import partial
from pathlib import Path
from types import SimpleNamespace

SCRIPT = Path(__file__).resolve()
SOURCES = {"baseline": SCRIPT.parent / "baseline/src", "current": Path.cwd() / "src"}
BUDGET = 25_000
WARM = 10


def load(src):
    sys.path.insert(0, str(src))
    from membrain import notes, service
    from membrain.build_identity import BUILD_ID
    from membrain.helpers import Principal
    from membrain.storage import Database

    for module in (notes, service):
        if Path(module.__file__).resolve().parent != (src / "membrain").resolve():
            raise RuntimeError(f"Wrong build imported: {module.__file__}")
    db = Database(os.environ["MEMORY_DATABASE_URL"])
    return service.MemoryService(db), notes, Principal, BUILD_ID


def reader(src):
    service, notes, principal, build = load(src)
    with closing(service.database):
        print(build, flush=True)
        for request in sys.stdin:
            tenant, owner, brain = json.loads(request)
            client = SimpleNamespace(timeline=partial(service.timeline, principal(tenant, owner), brain))
            start = time.perf_counter_ns()
            response = notes.list_notes(client)
            rendered = notes.render_notes(response, budget=BUDGET) or ""
            elapsed = (time.perf_counter_ns() - start) / 1e6
            print(json.dumps([elapsed, rendered, response]), flush=True)


def seed(service, notes, principal, turns):
    from test_timeline import Brain

    from membrain.helpers import uid

    owner = principal(uid(), uid())
    brain = Brain(service, owner)
    messages, saved = {}, {}
    for turn, text in enumerate(turns, 1):
        event = brain.say(text, conversation=f"chat-{turn}")
        note = notes.store_note(service, owner, brain.brain, {
            "request_id": uid(), "text": text, "kind": "routine", "source_event_ids": [event]})
        if note["source_event_ids"] != [event]:
            raise RuntimeError("Incorrect note source during setup")
        messages[event] = saved[note["note_id"]] = turn
    raw = brain.timeline(roles=("user",), max_characters=200_000, max_item_characters=20_000, limit=1000)
    if not raw["complete"] or {item["event_id"] for item in raw["items"]} != messages.keys():
        raise RuntimeError("Incomplete original messages during setup")
    identity = [owner.tenant_id, owner.principal_id, brain.brain]
    return identity, {"message_to_turn": messages, "note_to_turn": saved,
                      "raw": [{"event_id": row["event_id"], "text": row["text"]}
                              for row in reversed(raw["items"])]}


def coverage(case, result):
    messages, saved = case["message_to_turn"], case["note_to_turn"]
    shown = [item for item in result["items"]
             if any(f"(id: {item['event_id']})" in line for line in result["lines"])]
    return {
        "rendered_turns": sorted(saved[item["event_id"]] for item in shown),
        "source_turns": sorted({messages[event] for item in shown for event in item["source_event_ids"]}),
        "statement_turns": sorted({messages[ref["event_id"]] for item in shown
                                   for ref in item.get("statement_sources", [])}),
        "evolution_turns": sorted({messages[ref["event_id"]] for item in shown
                                   for ref in item.get("choice_evolution", {}).get("sources", [])}),
    }


def measure(case, identity, workers, index):
    order = list(workers)
    for repeat in range(WARM + 1):
        for arm in (order if (repeat + index) % 2 == 0 else reversed(order)):
            process = workers[arm]
            print(json.dumps(identity), file=process.stdin, flush=True)
            result = process.stdout.readline()
            if not result:
                raise RuntimeError(f"{arm} reader stopped")
            elapsed, rendered, response = json.loads(result)
            if not repeat:
                case[arm] = {"rendered": rendered, "lines": rendered.splitlines(),
                             "items": response["items"], "complete": response["complete"],
                             "first_ms": elapsed, "warm_ms": []}
                case[arm]["coverage"] = coverage(case, case[arm])
            else:
                first = case[arm]
                if (rendered != first["rendered"] or response["items"] != first["items"]
                        or response["complete"] != first["complete"]):
                    raise RuntimeError(f"Unstable read in {arm} case {case['id']}, pass {repeat}")
                first["warm_ms"].append(elapsed)


def stats(values):
    return {"n": len(values), "median": statistics.median(values),
            "p95": sorted(values)[math.ceil(len(values) * .95) - 1]}


def compare(cases):
    if not cases or len({case["id"] for case in cases}) != len(cases):
        raise ValueError("Expected nonempty cases with unique IDs")
    service, notes, principal, _ = load(SOURCES["current"])
    sys.path.insert(1, str(Path.cwd() / "tests"))
    workers, builds = {}, {}
    with ExitStack() as stack:
        stack.callback(service.database.close)
        for arm, src in SOURCES.items():
            worker = stack.enter_context(subprocess.Popen(
                [sys.executable, "-I", "-B", SCRIPT, "--reader", src],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8"))
            builds[arm] = worker.stdout.readline().strip()
            if not builds[arm]:
                raise RuntimeError(f"Cannot load {arm}")
            workers[arm] = worker
        for index, case in enumerate(cases):
            identity, data = seed(service, notes, principal, case["turns"])
            case.update(data)
            measure(case, identity, workers, index)
    summary = {arm: {"first_ms": stats([case[arm]["first_ms"] for case in cases]),
                     "warm_ms": stats([t for case in cases for t in case[arm]["warm_ms"]])}
               for arm in workers}
    return {"builds": builds, "budget": BUDGET, "summary": summary, "cases": cases}


def isolated(cases):
    os.environ.update(MEMBRAIN_SEMANTIC="0", PYTHONDONTWRITEBYTECODE="1", PYTHON_DOTENV_DISABLED="1")
    sys.path.insert(0, str(SOURCES["current"]))
    from membrain import desktop, embedded_database, local_profile

    with tempfile.TemporaryDirectory(prefix="mb-choice-") as tmp:
        root = Path(tmp) / "brain"
        with socket.socket() as api, socket.socket() as db:
            api.bind(("127.0.0.1", 0))
            db.bind(("127.0.0.1", 0))
            ports = api.getsockname()[1], db.getsockname()[1]
        profile = local_profile.ensure_profile(
            root, api_port=ports[0], database_port=ports[1], database_engine="embedded")
        try:
            desktop._prepare_database(profile)
            os.environ["MEMORY_DATABASE_URL"] = profile.database_url
            return compare(cases)
        finally:
            embedded_database.stop(local_profile.load_profile(root))


if __name__ == "__main__":
    arg, dest = sys.argv[1:]
    if arg == "--reader":
        reader(Path(dest))
    else:
        output = Path(dest)
        if output.exists():
            raise FileExistsError(output)
        result = isolated(json.loads(Path(arg).read_text(encoding="utf-8-sig")))
        with output.open("x", encoding="utf-8") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
        print(json.dumps(result["summary"]))
