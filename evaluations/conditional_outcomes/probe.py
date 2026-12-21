"""Exercise installed host memory. Decisions are made before generating the next packet."""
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
work = runpy.run_path(str(HERE / "workload.py"))
measure, packet = work["measure"], work["packet"]
VALUES = ["level one column packing", "level three column packing",
          "level five column packing", "level nine column packing"]
PURPOSES = ["archiving snapshots", "sending updates", "shipping diagnostics", "exporting readings"]
LEVELS = [1, 3, 5, 9]


def run(directory, profile, case):
    name, settings, orientation = case
    project = workspace.label(os.getcwd())
    assert project
    with socket.socket() as a, socket.socket() as b:
        a.bind(("127.0.0.1", 0))
        b.bind(("127.0.0.1", 0))
        api, db = a.getsockname()[1], b.getsockname()[1]
    local_profile.ensure_profile(directory, api_port=api, database_port=db, database_engine="embedded")
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            known, roots, frozen = {}, {}, {}
            for phase, trials in enumerate(([0, 1, 2], [0], [3])):
                server = create_server(client, directory=directory)
                rows = []
                for i in trials:
                    if phase != 1:
                        rows.append((i, f"I used {VALUES[i]} for {PURPOSES[i]}.", None))
                    signal = orientation if i < 2 and phase == 0 else not orientation
                    data = packet(1000 * profile + 10 * phase + i, signal)
                    normal, columns = measure(data, LEVELS[i])
                    kind = "benefit" if columns < normal else "cost"
                    change = "saved" if kind == "benefit" else "added"
                    rows.append((i, f"For {settings[i]} that layout {change} {abs(normal - columns)} bytes.", kind))
                for n, (_, text, _) in enumerate(rows):
                    session = f"trial-{phase}-{n}"
                    host.prompt_context(directory, session, text, turn_id="1", workspace=project)
                    host.finish_turn(directory, session, "OK.", turn_id="1", workspace=project)
                page = call(server, "memory_consolidate")
                scoped = "same_as" in page["instructions"]
                if phase:
                    prior = [r for r in page["earlier"] if r.get("outcome_root")]
                    assert len(prior) == 1 and prior[0]["id"] == known[0]
                    if scoped:
                        assert set(roots.values()) <= {r["root"] for r in prior[0]["conditions"]}
                entries = []
                for (i, text, kind), m in zip(rows, page["messages"], strict=True):
                    assert text == m["text"]
                    if not kind:
                        known[i] = m["id"]
                        fields = dict(value=VALUES[i], purpose=PURPOSES[i], mode="use", action="used")
                    else:
                        claim = dict(choice=known[i], kind=kind, quote=text)
                        if i:
                            claim["compare_to"] = known[0]
                        if scoped:
                            setting = i // 2
                            condition = {"quote": settings[i]}
                            if setting in roots:
                                condition["same_as"] = roots[setting]
                            roots.setdefault(setting, m["id"])
                            claim["condition"] = condition
                        fields = {"outcome": claim}
                    entries.append(dict(id=m["id"], experience=fields, cues=["archive size"]))
                saved = call(server, "memory_consolidate", cues=entries)
                assert len(saved["linked_outcomes"]) == len(trials) and not saved["unconfirmed_outcomes"]
                server = create_server(client, directory=directory)
                context = call(server, "memory_decisions")["context"]
                times = []
                for _ in range(5):
                    start = time.perf_counter()
                    repeated = call(server, "memory_decisions")["context"]
                    times.append(round(1000 * (time.perf_counter() - start), 3))
                    assert repeated == context
                print(json.dumps(dict(profile=name, phase=phase, timing=times, chars=len(context),
                                      available="No complete" not in context, scoped=scoped)))
                for region in range(3):
                    aliases = settings[2 * region:2 * region + 2]
                    selected = work["advice"](context, aliases[0])
                    raw = work["raw"](context, aliases)
                    frozen.setdefault(region, selected)
                    # Identical single-pass fallback, including for an unfamiliar stream.
                    decisions = dict(current=selected, raw=raw, frozen=frozen[region])
                    for trial in range(3):
                        form = (orientation if region == 0 and phase == 0 else not orientation)
                        if region == 2:
                            form = (profile + phase + trial) % 2 == 0
                        seed = 100000 + 1000 * profile + 100 * phase + 10 * region + trial
                        held_out = packet(seed, form)
                        sizes = measure(held_out)
                        pilot = measure(held_out[:4 * 128])
                        print(json.dumps(dict(profile=name, phase=phase, region=region, seed=seed, sizes=sizes,
                                              pilot=int(pilot[1] < pilot[0]), **decisions)))
    finally:
        desktop.stop(directory)


if __name__ == "__main__":
    os.environ.update(MEMBRAIN_SEMANTIC="0", MEMBRAIN_ACTIVITY_INFERENCE="0", PYTHON_DOTENV_DISABLED="1")
    fixtures = json.loads((HERE / "fixtures.json").read_text(encoding="utf-8"))
    for i, fixture in enumerate(fixtures):
        with tempfile.TemporaryDirectory(prefix="mb-revise-") as temp:
            run(Path(temp) / "brain", i, fixture)
