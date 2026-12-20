"""Measure what memory_consolidate offers before a host labels any new result."""
import json
import os
import runpy
import socket
import tempfile
import time
from pathlib import Path

from membrain import desktop, host, local_profile, workspace
from membrain.mcp_server import create_server

call = runpy.run_path(str(Path(__file__).resolve().parents[1] / "transfer" / "probe.py"))["call"]
NOISE = ["guitar practice", "folding envelopes", "paper sculpture", "making calendars", "sketching statues"]


def use(value, purpose):
    return f"I used {value} for {purpose}."


def run(directory, tasks, group):
    with socket.socket() as a, socket.socket() as b:
        a.bind(("127.0.0.1", 0))
        b.bind(("127.0.0.1", 0))
        api, db = a.getsockname()[1], b.getsockname()[1]
    local_profile.ensure_profile(directory, api_port=api, database_port=db, database_engine="embedded")
    project = workspace.label(os.getcwd())
    assert project
    try:
        host.start(directory)
        with host.ready_client(directory) as client:
            server = create_server(client, directory=directory)

            def collect(rows, stage):
                for session, text in rows:
                    host.prompt_context(directory, session, text, turn_id=stage, workspace=project)
                    host.finish_turn(directory, session, "OK.", turn_id=stage, workspace=project)
                assert "memory_consolidate" in host.consolidation_notice(client)
                page = call(server, "memory_consolidate")
                assert [m["text"] for m in page["messages"]] == [r[1] for r in rows]
                return page

            def seed(choices, histories, stage):
                rows = [(f"{stage}-{i}", use(v, p)) for i, (v, p) in enumerate(choices)]
                for i, task in enumerate(histories):
                    rows.extend([(f"good-{i}", task[2]), (f"bad-{i}", task[3])])
                page = collect(rows, stage)
                ids = [m["id"] for m in page["messages"]]
                entries = [dict(id=ids[i], cues=[p], experience=dict(mode="use", action="used", value=v, purpose=p))
                           for i, (v, p) in enumerate(choices)]
                for i, task in enumerate(histories):
                    for kind, text in zip(("benefit", "cost"), task[2:4], strict=True):
                        claim = dict(choice=ids[i], kind=kind, quote=text)
                        entries.append(dict(id=ids[len(entries)], cues=[task[4]], experience={"outcome": claim}))
                result = call(server, "memory_consolidate", cues=entries)
                print(json.dumps(dict(group=group, stage=stage, indexed=result["experiences_indexed"],
                                      unconfirmed=len(result.get("unconfirmed_outcomes", [])))))

            seed([t[:2] for t in tasks], tasks, "past")
            seed([t[5:7] for t in tasks] + [("pencils", p) for p in NOISE], [], "recent")
            # All subsequent measurements use real handouts. No annotations, hints or target IDs
            # for the new reports have been sent to the plugin.
            rows = [(f"recent-{i}" if t[8] else f"new-{i}", t[7]) for i, t in enumerate(tasks)]
            rows.extend([(f"extra-{i}", f"What is the square of {i}?") for i in range(11, 14)])
            page = collect(rows, "now")
            earlier = page.get("earlier", [])
            assert len(earlier) + len(page.get("anchors", [])) <= 4
            old = {m["text"]: m for m in earlier}
            for i, t in enumerate(tasks):
                root = old.get(use(*t[:2]), {})
                target = old.get(use(*t[5:7]), {})
                first = root.get("first_outcome") == t[2]
                latest = dict(choice=root.get("id"), text=t[3]) in root.get("later_outcomes", [])
                print(json.dumps(dict(task=group * 2 + i, choice=bool(target), root=bool(root), first=first,
                                      latest=latest, complete=bool(target and first and latest),
                                      session=bool(target and target.get("session") == page["messages"][i]["session"]))))
            times = []
            for _ in range(10):
                start = time.perf_counter()
                again = call(server, "memory_consolidate")
                times.append(round(1000 * (time.perf_counter() - start), 3))
                assert again == page
            size = len(json.dumps(page, ensure_ascii=False, separators=(",", ":")))
            print(json.dumps(dict(group=group, characters=size, warm_ms=times)))
            # Leave all new messages unlinked. Even an exact cue or session hit cannot authorize a comparison.
            call(server, "memory_consolidate", cues=[])
            context = call(server, "memory_decisions")["context"]
            assert not any(t[7] in context for t in tasks)
            probe = [(f"negative-{i}", q) for i, q in enumerate([
                "My neighbor had a problem with the alarm.", "Would lint affect a piano?",
                "I was writing a story about a frozen lake.", "What is the capital of Canada?",
                "I saw glare in a photograph."])]
            negative = collect(probe, "negative")
            print(json.dumps(dict(group=group, negative_roots=sum(bool(r.get("outcome_root"))
                                                                  for r in negative.get("earlier", [])))))
    finally:
        desktop.stop(directory)


if __name__ == "__main__":
    os.environ.update(MEMBRAIN_SEMANTIC="0", MEMBRAIN_ACTIVITY_INFERENCE="0", PYTHON_DOTENV_DISABLED="1")
    data = json.loads(Path(__file__).with_name("cases.json").read_text(encoding="utf-8"))
    for n in range(4):
        with tempfile.TemporaryDirectory(prefix="mb-review-comparison-") as root:
            run(Path(root) / "brain", data[2 * n:2 * n + 2], n)
