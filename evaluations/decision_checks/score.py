"""Score paired decisions, charging for all pilot queries used by each policy."""
import collections
import json
import statistics
import sys
from pathlib import Path

old, new = [[json.loads(line) for line in Path(p).read_text().splitlines()] for p in sys.argv[1:]]
fixture = "sensor.json" if old[0].get("workload") == "sensor" else "fixtures.json"
spec = json.loads(Path(__file__).with_name(fixture).read_text())
assert len(old) == len(new) == len(spec["profiles"]) * len(spec["scenarios"])
results = collections.defaultdict(list)
seen = set()
for a, b in zip(old, new, strict=True):
    assert a.get("workload", "sum") == b.get("workload", "sum")
    key = (a["profile"], a["trial"])
    assert key not in seen
    seen.add(key)
    assert all(a[k] == b[k] for k in ("profile", "trial", "scenario", "fit", "pilots", "target"))
    pilots = b["pilots"]
    probe_work = sum(sum(pair) for pair in pilots)
    choose = int(all(scan - index > spec["margin"] for scan, index in pilots))
    changed = b["fit"] != "match"
    text_verify = changed or not a.get("recurring")
    target = b["target"]
    assert target[0] != target[1]
    for policy, choice, probe in [
        ("scan", 0, False), ("index", 1, False), ("prior", a["choice"], False),
        ("signal", choose if changed else a["choice"], changed),
        ("text+check", choose if text_verify else a["choice"], text_verify),
        ("always", choose, True), ("plugin", b["choice"], b["plan"] == "verify"),
        ("best", target.index(min(target)), False),
    ]:
        results[policy].append((target[choice] == min(target), int(probe), target[choice], probe_work * probe))

print("policy correct probes target pilots total")
for policy, rows in results.items():
    counts = list(map(sum, zip(*rows)))
    print(policy, *counts, sum(counts[2:]))
for attr in ("scenario", "confidence", "fit", "action", "contrary", "reason", "shift"):
    if attr not in new[0]:
        continue
    print(attr, "n prior signal always plugin")
    for group in dict.fromkeys(r[attr] for r in new):
        indices = [i for i, r in enumerate(new) if r[attr] == group]
        print(group, len(indices), *(sum(results[p][i][0] for i in indices)
                                     for p in ("prior", "signal", "always", "plugin")))
for p in ("prior", "signal", "always", "text+check"):
    print("paired", p, "-> plugin", collections.Counter((a[0], b[0])
          for a, b in zip(results[p], results["plugin"], strict=True)))
for version, data in (("prior", old), ("plugin", new)):
    for attr in ("read_ms", "plan_ms", "verify_ms", "chars"):
        for first in (True, False):
            values = [r[attr] for r in data if attr in r and (r["trial"] == 0) == first]
            if values:
                print(version, attr, "first" if first else "later", len(values),
                      "median", round(statistics.median(values), 3))
