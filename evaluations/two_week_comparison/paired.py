"""Reduce scored output to paired, text-free counts. Exclude secrets, local paths and message IDs."""
import json
import sys
from collections import Counter
from pathlib import Path

from score import ARMS, LABELS

data = json.loads(Path(sys.argv[1]).read_text())
arms = data["profiles"]
profiles = []
pairs = Counter()
for trio in zip(*(arms[a] for a in ARMS), strict=True):
    base = trio[0]["profile"]
    assert all(x["profile"] == base and x["before"] == 86 and x["after"] == 83 for x in trio)
    assert all(x["storage"]["loaded_events"] == 115 and x["safety"]["questions_saved"] == 0 for x in trio)
    compact = []
    for x in trio:
        compact.append(dict(hits={k: sum(row[k] for row in x["score"]) for k in LABELS},
                            tokens=x["tokens"]["total"], live=x["storage"]["growth_live"],
                            allocated=x["storage"]["growth_allocated"]))
    profiles.append(compact)
    for a, b, c in zip(*(x["score"] for x in trio), strict=True):
        assert a["group"] == b["group"] == c["group"] and a["required"] == b["required"] == c["required"]
        for label in LABELS:
            pairs[f"{label}_{a[label]}{b[label]}{c[label]}"] += 1
print(json.dumps(dict(arms=data["arms"], paired=pairs, order=ARMS, profiles=profiles,
                      diagnostics=json.loads(Path(sys.argv[2]).read_text())), ensure_ascii=False, indent=2))
