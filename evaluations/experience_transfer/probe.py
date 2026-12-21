"""Measure supplied paraphrases separately from both the initial page and a literal second read."""
import json
import os
import runpy
import socket
import tempfile
import time
from pathlib import Path

from membrain import desktop, host, local_profile, workspace
from membrain.mcp_server import create_server

HERE = Path(__file__).resolve().parent
call = runpy.run_path(str(HERE.parent / "transfer" / "probe.py"))["call"]
OTHER = [
    ["a compass", "planning a route", "My hike took three hours longer.", "cost", "travel time"],
    ["a rain gauge", "tracking storms", "The water froze inside the tube.", "cost", "water level"],
    ["a bell", "calling the dog", "The sound woke the baby.", "cost", "noise"],
    ["a kiln", "firing tiles", "The surface cracked during cooling.", "cost", "heat damage"],
]
NOISE = ["art lessons", "geometry", "playing darts", "designing clocks", "making signs", "journal writing"]
NEGATIVE = [
    ("My radio picked up a hum.", ["radio reception", "background hum"]),
    ("The price of bottled water fell.", ["bottled water", "price drop"]),
    ("The shop was closed for two hours.", ["business hours", "shop closure"]),
    ("My guitar is out of tune.", ["guitar tuning"]),
    ("I can read sheet music.", ["reading music"]),
]


def use(row):
    return f"I used {row[0]} for {row[1]}."


def size(obj):
    return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))


def run(directory, past, current, group):
    with socket.socket() as a, socket.socket() as b:
        a.bind(("127.0.0.1", 0))
        b.bind(("127.0.0.1", 0))
        api, db = a.getsockname()[1], b.getsockname()[1]
    project = workspace.label(os.getcwd())
    assert project
    local_profile.ensure_profile(directory, api_port=api, database_port=db, database_engine="embedded")
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            server = create_server(client, directory=directory)

            def tool(**kw):
                return call(server, "memory_consolidate", **kw)

            def collect(rows, stage):
                for session, text in rows:
                    host.prompt_context(directory, session, text, turn_id=stage, workspace=project)
                    host.finish_turn(directory, session, "OK.", turn_id=stage, workspace=project)
                assert "memory_consolidate" in host.consolidation_notice(client)
                page = tool()
                assert [m["text"] for m in page["messages"]] == [r[1] for r in rows]
                return page

            def seed(choices, stage, reports=False):
                rows = [(f"{stage}-{i}", use(t)) for i, t in enumerate(choices)]
                if reports:
                    rows.extend((f"result-{i}", t[2]) for i, t in enumerate(choices))
                ids = [m["id"] for m in collect(rows, stage)["messages"]]
                entries = [dict(id=ids[i], cues=[t[1]], experience=dict(mode="use", value=t[0],
                                purpose=t[1], action="used")) for i, t in enumerate(choices)]
                if reports:
                    for i, t in enumerate(choices):
                        claim = dict(choice=ids[i], quote=t[2], kind=t[3])
                        entries.append(dict(id=ids[len(entries)], cues=[t[4]], experience={"outcome": claim}))
                receipt = tool(cues=entries)
                assert receipt["experiences_indexed"] == len(entries) and not receipt.get("unconfirmed_outcomes")

            seed(past + OTHER, "past", True)
            seed(current + [["paper", t] for t in NOISE], "recent")
            negative = collect([(f"control-{i}", n[0]) for i, n in enumerate(NEGATIVE)], "control")
            control = {}
            if "search=" in negative["instructions"]:
                control = tool(search=[dict(id=m["id"], phrases=n[1]) for m, n in
                                       zip(negative["messages"][:4], NEGATIVE[:4], strict=True)])
            tool(cues=[])
            assert all(n[0] not in call(server, "memory_decisions")["context"] for n in NEGATIVE)
            rows = [(f"recent-{i}" if t[4] else f"later-{i}", t[2]) for i, t in enumerate(current)]
            rows += [(f"neutral-{i}", f"What is the square of {i}?") for i in range(21, 24)]
            page = collect(rows, "now")
            enabled = "search=" in page["instructions"]
            plain, extra, timings, lookup = {}, {}, [], []
            ids = [m["id"] for m in page["messages"][:2]]
            request = [dict(id=seq, phrases=t[3]) for seq, t in zip(ids, current, strict=True)]
            if enabled:
                plain = tool(search=[dict(id=seq, phrases=[t[2]]) for seq, t in zip(ids, current, strict=True)])
            for _ in range(6):
                tick = time.perf_counter()
                again = tool()
                split = time.perf_counter()
                assert again == page
                timings.append(round((split - tick) * 1000, 3))
                if enabled:
                    found = tool(search=request)
                    lookup.append(round((time.perf_counter() - tick) * 1000, 3))
                    assert not extra or extra == found
                    extra = found

            def earlier(*pages):
                assert all(len(p.get("earlier", [])) + len(p.get("anchors", [])) <= 4 for p in pages)
                return {r["text"]: r for p in pages for r in p.get("earlier", [])}

            first, literal, full = earlier(page), earlier(page, plain), earlier(page, extra)
            print(json.dumps(dict(group=group, characters=size(page), extra=size(extra) if enabled else 0,
                                  request=size(dict(search=request)) if enabled else 0, initial_ms=timings,
                                  total_ms=lookup, controls=len(earlier(negative)), added=len(earlier(control)),
                                  hits=len(earlier(extra)))))
            # Only now does the scripted judge use the intended pair. It may cite
            # an exact result on a visible original, never an answer from the search.
            kinds = json.loads((HERE / "judgments.json").read_text(encoding="utf-8"))
            entries, scores = [], []
            for i, (old, new) in enumerate(zip(past, current, strict=True)):
                def complete(pool, old=old, new=new):
                    return use(new) in pool and pool.get(use(old), {}).get("first_outcome") == old[2]

                scores.append(dict(task=2 * group + i, initial=complete(first), literal=complete(literal),
                                   available=complete(full), choice=use(new) in full, history=use(old) in full))
                if complete(full):
                    claim = dict(choice=full[use(new)]["id"], compare_to=full[use(old)]["id"],
                                 kind=kinds[group * 2 + i], quote=new[2])
                    entries.append(dict(id=ids[i], cues=["reported effect"], experience={"outcome": claim}))
            receipt = tool(cues=entries)
            context = call(server, "memory_decisions")["context"]
            for i, row in enumerate(scores):
                texts = [use(past[i]), past[i][2], use(current[i]), current[i][2]]
                linked = ids[i] in receipt.get("linked_outcomes", [])
                print(json.dumps(dict(row, linked=linked, returned=linked and all(t in context for t in texts))))
    finally:
        desktop.stop(directory)


if __name__ == "__main__":
    os.environ.update(MEMBRAIN_SEMANTIC="0", MEMBRAIN_ACTIVITY_INFERENCE="0", PYTHON_DOTENV_DISABLED="1")
    datasets = [json.loads((HERE / name).read_text(encoding="utf-8")) for name in ("past.json", "current.json")]
    for n in range(6):
        with tempfile.TemporaryDirectory(prefix="mb-transfer-") as root:
            run(Path(root) / "brain", *(data[2 * n:2 * n + 2] for data in datasets), n)
