"""Summarize two probe runs and stress a one-off exception with fresh payloads."""
import json
import math
import runpy
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
work = runpy.run_path(str(HERE / "workload.py"))
profiles = {name: orientation for name, _, orientation in json.loads((HERE / "fixtures.json").read_text())}


def summarize(label, rows, field, fallback=0):
    correct = total = guided = 0
    for r in rows:
        action = r.get(field)
        if action is None:
            action = r["pilot"] if fallback == "pilot" else fallback
        else:
            guided += 1
        total += r["sizes"][action]
        correct += r["sizes"][action] == min(r["sizes"])
    print(label, field, fallback, len(rows), correct, total, guided)


def run(filename):
    records = [json.loads(line) for line in Path(filename).read_text().splitlines()]
    jobs = [r for r in records if "seed" in r]
    pages = [r for r in records if "timing" in r]
    assert len(jobs) == 108 and len(pages) == 12
    for phase in (None, 0, 1, 2):
        batch = [p for p in pages if phase is None or p["phase"] == phase]
        times = sorted(t for p in batch for t in p["timing"])
        print("reads", phase, len(times), statistics.median(times), times[math.ceil(.95 * len(times)) - 1],
              sum(p["chars"] for p in batch), sum(p["available"] for p in batch))
    for field in ("current", "raw", "frozen", "rows", "pilot"):
        summarize("all", jobs, field)
    summarize("all", jobs, "current", "pilot")
    for label, subset in (("shared", [j for j in jobs if j["phase"] < 2]),
                          ("changed", [j for j in jobs if j["region"] == 0 and j["phase"] > 0]),
                          ("unknown", [j for j in jobs if j["region"] == 2])):
        for field in ("current", "raw", "frozen"):
            summarize(label, subset, field)
    # Post-hoc stress case. Keep the same historical observations and decisions,
    # but the next packet now follows the original distribution after one exception.
    reverted = [dict(j, sizes=work["measure"](work["packet"](j["seed"] + 500000, profiles[j["profile"]])))
                for j in jobs if j["region"] == 0 and j["phase"] > 0]
    for field in ("current", "raw", "frozen"):
        summarize("one_off", reverted, field)
    return [(j["seed"], j["sizes"]) for j in jobs]


if __name__ == "__main__":
    prior, candidate = [run(filename) for filename in sys.argv[1:]]
    assert prior == candidate
