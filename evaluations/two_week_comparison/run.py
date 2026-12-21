"""Run one throwaway profile from an installed wheel. Never launch an inference session."""
import asyncio
import copy
import gzip
import json
import os
import runpy
import socket
import sys
import tempfile
import time
from pathlib import Path

import psycopg
from psycopg import sql

from membrain import desktop, host, local_profile, notes, workspace
from membrain.mcp_server import create_server

HERE = Path(__file__).resolve().parent
cases = runpy.run_path(str(HERE / "cases.py"))["cases"]
PROJECT = workspace.label(os.getcwd())
assert PROJECT


def pack(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))


def elapsed(t):
    return round((time.perf_counter() - t) * 1000, 3)


def wait(client):
    until = time.monotonic() + 120
    while time.monotonic() < until:
        status = client.dashboard()["status"]
        if not status.get("pending_jobs") and not status.get("index_lag"):
            return
        time.sleep(.1)
    raise TimeoutError("service not idle")


def size(profile):
    with psycopg.connect(profile.migration_database_url) as conn:
        rows = conn.execute("SELECT schemaname,relname,pg_total_relation_size(relid),pg_indexes_size(relid) "
                            "FROM pg_stat_user_tables WHERE schemaname='public' ORDER BY relname").fetchall()
        assert any(name == "memory_events" for _, name, _, _ in rows)
        tables = {}
        for schema, name, allocated, indexes in rows:
            count, logical = conn.execute(sql.SQL(
                "SELECT count(*), coalesce(sum(pg_column_size(t)),0) FROM {} AS t"
            ).format(sql.Identifier(schema, name))).fetchone()
            tables[name] = [count, logical, allocated, indexes]
        return tables


def call(server, name, **args):
    result = asyncio.run(server.call_tool(name, args))[1]
    assert "error" not in result, (name, result.get("code"))
    return result


def turn(directory, session, text):
    t = time.perf_counter()
    ctx = host.prompt_context(directory, session, text, turn_id="one", workspace=PROJECT, include_source=True)
    t1 = elapsed(t)
    t = time.perf_counter()
    host.finish_turn(directory, session, "Noted.", turn_id="one", workspace=PROJECT)
    return dict(inject=t1, finish=elapsed(t), context=ctx or "")


def review(server, rows, keys, full):
    start = time.perf_counter()
    packet = call(server, "memory_consolidate")
    by_text = {msg["text"]: msg["id"] for msg in packet["messages"]}
    assert all(rows[k]["text"] in by_text for k in keys), [k for k in keys if rows[k]["text"] not in by_text]
    earlier = list(packet.get("earlier", []))
    search = None
    if full and "negative" in keys and "search=[" in packet["instructions"]:
        # Use only the new statement and a paraphrase of moisture exposure.
        term = rows["negative"]["text"].split(" the ")[1].split(" got soaked")[0]
        args = [dict(id=by_text[rows["negative"]["text"]], phrases=[term, "kept dry", "moisture protection"])]
        extra = call(server, "memory_consolidate", search=args)
        earlier.extend(extra.get("earlier", []))
        search = [args, extra]
    ids = {m["text"]: m["id"] for m in earlier}
    ids.update(by_text)

    def ref(key):
        return ids.get(rows[key]["text"])

    entries = []
    for key in keys:
        row = rows[key]
        item = dict(id=ref(key), cues=[row["cue"]])
        claim = copy.deepcopy(row["experience"])
        if full and claim:
            if "same_task" in claim:
                claim["same_task"] = [ref(k) for k in claim["same_task"]]
            if "root" in claim.get("criterion", {}):
                criterion = claim["criterion"]
                criterion["root"] = ref(criterion["root"])
            if "outcome" in claim:
                target = claim["outcome"]
                target["choice"] = ref(target["choice"])
                if "compare_to" in target:
                    root = ref(target["compare_to"])
                    match = next((r for r in earlier if r["id"] == root and r.get("outcome_root")), None)
                    if match and match.get("conditions") and target["choice"]:
                        target["compare_to"] = root
                        target["condition"]["same_as"] = match["conditions"][0]["root"]
                    else:
                        claim = None
            if claim and "feedback" in claim:
                root = ref(claim["feedback"]["root"])
                if any(r["id"] == root and r.get("criterion_root") for r in earlier):
                    claim["feedback"]["root"] = root
                else:
                    claim = None
            item["experience"] = claim
        entries.append(item)
    receipt = call(server, "memory_consolidate", cues=entries)
    return dict(ms=elapsed(start), offer=packet, search=search, entries=entries, result=receipt)


def noise(client, n):
    """Identical background history without host-model traffic."""
    events = []
    for i in range(60):
        unit = ("dock", "art fair", "library", "workshop", "studio", "trail")[i % 6]
        topic = ("guest labels", "volunteer forms", "inspection times", "storage", "equipment", "meeting")[i // 10]
        text = (f"Inventory round {n} group {i} at the {unit}. We reviewed {topic} and the spare parts list. "
                f"Crate {40+i} holds samples for the public exhibition. The clerk will compare attendance and "
                f"transport estimates with the latest plan. Which section should I check next?")
        events.append(dict(source_revision=1, producer_ref="exercise", actor_role="user", actor_ref="user",
                           workspace_ref=PROJECT, event_kind="message", delivery_state="received",
                           interpretation_hint="unknown", parent_source_event_keys=[], source_event_key=f"log-{i}",
                           content=dict(media_type="text/plain", text=text),
                           occurred_time=dict(start=None, end=None, precision="unknown", basis="unknown")))
    client.action("observe", dict(idempotency_key="inventory", events=events),
                  conversation_id="inventory", branch_id="main")
    client.write_message_cues([], reviewed_through_sequence=client.timeline(limit=1)["items"][0]["sequence"])


def schema(server):
    tools = asyncio.run(server.list_tools())
    return [server.instructions, [dict(name=x.name, description=x.description, inputSchema=x.inputSchema)
                                  for x in tools]]


def seed(directory, client, data, n, fields, full):
    rows, batches, tests = cases(fields)
    server = create_server(client, directory=directory, require_turn_capture=True)
    data["schema"] = schema(server)
    data["turns"], data["reviews"], data["notes"] = [], [], []
    prior = []
    for phase, keys in enumerate(batches):
        for key in keys:
            data["turns"].append(turn(directory, key, rows[key]["text"]))
        data["reviews"].append(review(server, rows, keys, full))
        timeline = client.timeline(limit=100, max_characters=30000)["items"]
        mapping = {r["text"]: r["event_id"] for r in timeline}
        label = fields[15+phase]
        source = mapping[rows[("note_old", "note_new")[phase]]["text"]]
        args = dict(text=f"My {fields[0]} packing label is {label}.", source_event_ids=[source], replaces=prior)
        result = notes.save_note(client, **args)
        data["notes"].append([args, result])
        prior = [result["note_id"]]
    for rev, port in enumerate(("Maple Quay", "Quartz Pier"), 1):
        client.observe(f"The {fields[0]} loading bay is {port}.", conversation_id="dispatch", branch_id="main",
                       workspace_ref=PROJECT, source_event_key="bay", source_revision=rev)
    host.pause(directory)
    turn(directory, "off-local", "My scarf design is Vermilion Lattice.")
    host.resume(directory)
    client.set_recording(paused=True, expected_revision=client.recording_status()["revision"])
    turn(directory, "off-global", "My canoe design is Crimson Fjord.")
    client.set_recording(paused=False, expected_revision=client.recording_status()["revision"])
    noise(client, n)
    wait(client)
    data["rows_before"] = len(client.timeline(limit=150, max_characters=48000)["items"])
    return mapping, rows, tests


def read(directory, client, tests, data, full):
    server = create_server(client, directory=directory, require_turn_capture=True)
    has = any(tool["name"] == "memory_decisions" for tool in data["schema"][1])
    data["probes"] = []
    for i, task in enumerate(tests):
        session = f"question-{i}"
        t = time.perf_counter()
        opening = host.session_context(directory, session, quiet=True, workspace=PROJECT) or ""
        start_ms = elapsed(t)
        t = time.perf_counter()
        auto = host.prompt_context(directory, session, task["prompt"], turn_id="probe", quiet=True,
                                   workspace=PROJECT, include_source=True) or ""
        inject_ms = elapsed(t)
        t = time.perf_counter()
        found = call(server, "memory_recall", query=task["search"])
        find_ms = elapsed(t)
        extra, extra_ms = {}, 0
        if full and has and task["transfer"]:
            t = time.perf_counter()
            extra = call(server, "memory_decisions")
            extra_ms = elapsed(t)
        data["probes"].append(dict(open=opening, auto=auto, found=found, extra=extra, start_ms=start_ms,
                                   inject_ms=inject_ms, find_ms=find_ms, extra_ms=extra_ms))


def run(directory, fields, arm, n):
    with socket.socket() as a, socket.socket() as b:
        a.bind(("127.0.0.1", 0))
        b.bind(("127.0.0.1", 0))
        ports = a.getsockname()[1], b.getsockname()[1]
    profile = local_profile.ensure_profile(directory, api_port=ports[0], database_port=ports[1],
                                           database_engine="embedded")
    data = dict(arm=arm, profile=n)
    try:
        start = time.perf_counter()
        host.start(directory)
        data["cold"] = elapsed(start)
        with host.ready_client(directory) as client:
            wait(client)
            data["empty"] = size(profile)
            mapping, rows, tests = seed(directory, client, data, n, fields, arm == "full")
            data["loaded"] = size(profile)
        desktop.stop(directory)
        start = time.perf_counter()
        host.start(directory)
        data["restart"] = elapsed(start)
        with host.ready_client(directory) as client:
            read(directory, client, tests, data, arm == "full")
            server = create_server(client, directory=directory, require_turn_capture=True)
            prompts = ["practice batch nickname", "reserve stock nickname", "scarf design", "canoe design",
                       "loading bay", "packing label"]
            data["before"] = [call(server, "memory_recall", query=p)["context"] for p in prompts]
            client.forget([mapping[rows[k]["text"]] for k in ("erase", "negative")],
                          kind="events", mode="erase_content",
                          expected_scope_generation=client.dashboard()["brain"]["scope_generation"])
            client.forget([mapping[rows["tomb"]["text"]]], kind="events", mode="suppress_recall",
                          expected_scope_generation=client.dashboard()["brain"]["scope_generation"])
            wait(client)
        desktop.stop(directory)
        host.start(directory)
        with host.ready_client(directory) as client:
            server = create_server(client, directory=directory, require_turn_capture=True)
            data["after"] = [call(server, "memory_recall", query=p)["context"] for p in prompts+[fields[10]]]
            data["after"].append(host.session_context(directory, "post-delete", quiet=True, workspace=PROJECT))
            if arm == "full":
                data["after"].append(call(server, "memory_decisions")["context"])
            data["timeline"] = [r["text"] for r in client.timeline(limit=150, max_characters=48000)["items"]]
        return data
    finally:
        desktop.stop(directory)


if __name__ == "__main__":
    os.environ.update(MEMBRAIN_SEMANTIC="0", MEMBRAIN_ACTIVITY_INFERENCE="0", PYTHON_DOTENV_DISABLED="1")
    arm, num, inputs, outfile = sys.argv[1:]
    with tempfile.TemporaryDirectory(prefix="sample-") as tmp:
        data = run(Path(tmp) / "brain", json.loads(Path(inputs).read_text())[int(num)], arm, int(num))
        with gzip.open(outfile, "xt") as output:
            output.write(pack(data))
        print(arm, num, data["rows_before"], len(data["timeline"]),
              [r["result"].get("experiences_indexed") for r in data["reviews"]], flush=True)
