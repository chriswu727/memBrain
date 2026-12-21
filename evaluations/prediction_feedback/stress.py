"""Randomized second domain. Replay the installed rules directly on synthetic verified inputs."""
import json
import random
import struct
import sys
from collections import Counter

from membrain.choice_outcomes import lessons
from membrain.decision_check import DecisionCheck, evaluate


def encode(n, dense, rng):
    density = rng.uniform(.075, .135) if dense else rng.uniform(.01, .05)
    ids = [i for i in range(n) if rng.random() < density]
    mask = bytearray(n // 8)
    for i in ids:
        mask[i // 8] |= 1 << (i % 8)
    fmt = f"<{len(ids)}H"
    sparse = struct.pack(fmt, *ids)
    assert list(struct.unpack(fmt, sparse)) == [i for i in range(n) if mask[i // 8] & (1 << (i % 8))]
    return len(mask), len(sparse)


def add(sources, items, t, costs, forecast=None):
    # Synthetic stand-ins for already checked references. Bypass host capture and source validation here.
    choice = t * 2 + 1
    items[choice] = dict(conversation_id=choice, text=f"{t}{t}")
    items[choice+1] = dict(text="here")
    result = dict(mode="outcome", sequence=choice+1, event_id=choice+1, choice=choice,
                  setting=dict(root=2, span=[0, 4]), stance="benefit" if costs[1] < costs[0] else "cost")
    if forecast and "direction" in forecast:
        result["prediction"] = dict(through=choice-1, direction=forecast["direction"], via=forecast["action"])
    sources.extend([dict(sequence=choice, mode="use", event_id=choice, value=[0, 1], purpose=[1, 2]), result])


def stream(seed, rate, coverage, track):
    rng = random.Random(seed)
    dense = bool(seed % 2)
    sources, items = [], {}
    for i in range(2):
        initial = encode(2040, dense, rng)
        add(sources, items, i, initial)
    last = int(initial[1] < initial[0])
    total = Counter()
    for t in range(2, 8):
        dense ^= rng.random() < rate
        proxy = dense ^ (rng.random() < .22)
        pairs = [dict(trial=i, baseline=x, option=y) for i, (x, y) in
                 enumerate((encode(n, proxy, rng) for n in (104, 152)), 1)]
        check, = lessons(sources, items).checks
        args = dict(ref="0"*24, stakes="routine", fit="match")
        plan = evaluate(check, DecisionCheck(**args))
        if plan["action"] == "verify":
            total["checks"] += 1
            total["pilot"] += sum(p["baseline"] + p["option"] for p in pairs)
            obs = dict(goal="minimize", pairs=pairs, margin=0)
            plan = evaluate(check, DecisionCheck(**args, observation=obs))
        selected = int(plan.get("direction") == "benefit")
        costs = encode(2040, dense, rng)
        winner = int(costs[1] < costs[0])
        total["correct"] += selected == winner
        total["chosen"] += costs[selected]
        total["last_correct"] += last == winner
        total["last_bytes"] += costs[last]
        if rng.random() < coverage:
            total["audited"] += 1
            total["extra"] += costs[1-selected]
            add(sources, items, t, costs, plan if track else None)
            last = winner
    return total


if __name__ == "__main__":
    for rate in (.18, .45):
        for coverage in (1, .5):
            totals = Counter()
            for i in range(256):
                totals.update(stream(954700 + i, rate, coverage, "--track" in sys.argv))
            print(json.dumps(dict(switch=rate, coverage=coverage, decisions=256*6,
                                  charged=totals["chosen"]+totals["pilot"],
                                  audited_cost=totals["chosen"]+totals["pilot"]+totals["extra"], **totals)))
