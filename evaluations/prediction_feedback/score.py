"""Score every held-out decision including defaults and charge both sides of every pilot."""
import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

old, new = [[json.loads(line) for line in Path(p).read_text().splitlines()] for p in sys.argv[1:]]
spec = json.loads(Path(__file__).with_name("streams.json").read_text())
keys = {(r["profile"], r["step"]) for r in old}
assert len(keys) == len(old) == len(new) == 12 * len(spec["streams"])
results = defaultdict(list)
audit = 0
for a, b in zip(old, new, strict=True):
    assert all(a[k] == b[k] for k in ("profile", "stream", "step", "last", "pilots", "target"))
    probes = sum(sum(pair) for pair in b["pilots"])
    best_pilot = int(all(x > y for x, y in b["pilots"]))
    costs = b["target"]
    assert costs[0] != costs[1]
    audit += sum(costs)
    for policy, choice, test in [
        ("sort", 0, False), ("heap", 1, False), ("last", b["last"], False),
        ("always", best_pilot, True), ("prior", a["choice"], a["plan"] == "verify"),
        ("candidate", b["choice"], b["plan"] == "verify"), ("oracle", costs.index(min(costs)), False),
    ]:
        results[policy].append((costs[choice] == min(costs), int(test), costs[choice], probes * test))

print("policy correct pilots selected validation selected+validation both_targets+validation")
for name, rows in results.items():
    totals = list(map(sum, zip(*rows)))
    print(name, *totals, sum(totals[2:]), audit + totals[3])
for key in ("stream", "step", "basis"):
    print(key, "count prior candidate prior_pilots candidate_pilots")
    for group in dict.fromkeys(r[key] for r in new):
        ix = [i for i, r in enumerate(new) if r[key] == group]
        print(group, len(ix), *(sum(results[p][i][k] for i in ix)
                                for k in (0, 1) for p in ("prior", "candidate")))
print("paired", Counter((a[0], b[0]) for a, b in zip(results["prior"], results["candidate"], strict=True)))
for data in (old, new):
    print("actions", Counter(r["action"] for r in data), "linked", sum(r["linked"] for r in data),
          "calls", sum(r["calls"] for r in data), "response characters", statistics.median(r["chars"] for r in data))
    for first in (True, False):
        times = [r["ms"] for r in data if (r["step"] == 0) == first]
        print("first" if first else "later", len(times), "median ms", round(statistics.median(times), 3))
