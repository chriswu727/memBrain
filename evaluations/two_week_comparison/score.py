"""Offline measurement only. Run in a separate environment with tiktoken 0.14.0."""
import gzip
import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

import tiktoken
from cases import cases

BPE = tiktoken.get_encoding("o200k_base")
ROOT = Path(__file__).resolve().parent
LABELS = ["open_auto", "with_search", "complete", "capped"]
ARMS = ["old", "common", "full"]


def compact(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))


def tok(x):
    return len(BPE.encode_ordinary(x if isinstance(x, str) else compact(x)))


def normalize(x):
    return " ".join(x.casefold().split())


def one(data, fields):
    rows, _, tasks = cases(fields)
    latency = defaultdict(list)
    score = []
    charges = Counter()
    catalog = sum(map(tok, data["schema"]))
    charges["capture"] = sum(tok(r["context"]) for r in data["turns"])
    latency["capture_prompt"] = [row["inject"] for row in data["turns"]]
    latency["finish"] = [row["finish"] for row in data["turns"]]
    latency["cold"] = [data["cold"]]
    latency["restart"] = [data["restart"]]
    annotations = Counter()
    for r in data["reviews"]:
        charges["review_input"] += tok({}) + tok(dict(cues=r["entries"]))
        charges["review_output"] += tok(r["offer"]) + tok(r["result"])
        if r["search"]:
            charges["review_input"] += tok(dict(search=r["search"][0]))
            charges["review_output"] += tok(r["search"][1])
        latency["review"].append(r["ms"])
        for field in ("linked_outcomes", "linked_feedback", "unconfirmed_outcomes", "unconfirmed_feedback"):
            annotations[field] += len(r["result"].get(field, []))
        annotations["indexed"] += r["result"].get("experiences_indexed", 0)
    for args, reply in data["notes"]:
        charges["note_payload"] += tok(args) + tok(reply)
    seen = []
    for i, (task, r) in enumerate(zip(tasks, data["probes"], strict=True)):
        prefix = r["open"] + "\n" + r["auto"]
        common = prefix + "\n" + r["found"]["context"]
        all_text = common + "\n" + r["extra"].get("context", "")
        capped = BPE.decode(BPE.encode_ordinary(all_text)[:4096])
        seen.append(all_text)
        answer = dict(group=task["group"], required=len(task["required"]))
        for stage, text in zip(LABELS, [prefix, common, all_text, capped], strict=True):
            text = normalize(text)
            count = sum(normalize(term) in text for term in task["required"])
            stale = any(normalize(term) in text for term in task["avoid"])
            answer[stage] = int(count == answer["required"] and not stale)
            if stage == "complete":
                answer["recovered"] = count
                answer["stale"] = int(stale)
        score.append(answer)
        charges["opening"] += tok(r["open"])
        charges["automatic"] += tok(r["auto"])
        charges["search"] += tok(dict(query=task["search"])) + tok(r["found"])
        if r["extra"]:
            charges["decision"] += tok({}) + tok(r["extra"])
            latency["decision"].append(r["extra_ms"])
        ms = r["start_ms"] + r["inject_ms"] + r["find_ms"]
        latency["warm" if i else "first"].append(ms + r["extra_ms"])
        if i:
            latency["warm_common"].append(ms)
            for metric in ("start_ms", "inject_ms", "find_ms"):
                latency[metric].append(r[metric])
    charges["total"] = sum(charges.values())
    charges["catalog"] = catalog
    charges["questions"] = sum(charges[k] for k in ("opening", "automatic", "search", "decision"))
    for name, value in (("before", data["before"]), ("after", data["after"]), ("timeline", data["timeline"])):
        assert all(isinstance(item, str) for item in value), name
    after = normalize(" ".join(data["after"] + data["timeline"]))
    before = normalize(" ".join(seen + data["before"]))
    checks = {}
    for label, key in (("erase", "erase"), ("suppress", "tomb"), ("outcome", "negative")):
        term = normalize(rows[key]["text"])
        checks[label + "_seen"] = int(term in before)
        checks[label + "_removed"] = int(term in before and term not in after)
        checks[label + "_leak"] = int(term in after)
    for label, term in (("off_local", "Vermilion Lattice"), ("off_server", "Crimson Fjord"),
                        ("old_source", "Maple Quay"), ("old_note", f"label is {fields[15]}")):
        checks[label + "_leak"] = int(normalize(term) in before + " " + after)
    checks["control_retained"] = int(rows["place"]["text"] in data["timeline"])
    checks["questions_saved"] = sum(task["prompt"] in data["timeline"] for task in tasks)
    storage = {}
    for area in ("empty", "loaded"):
        tables = data[area]
        for idx, key in enumerate(("rows", "live", "allocated", "indexes")):
            storage[f"{area}_{key}"] = sum(t[idx] for t in tables.values())
        storage[f"{area}_events"] = tables["memory_events"][0]
    for key in ("rows", "live", "allocated", "indexes"):
        storage["growth_"+key] = storage["loaded_"+key] - storage["empty_"+key]
    return dict(profile=data["profile"], score=score, tokens=dict(charges), latency=dict(latency), safety=checks,
                storage=storage, indexed=dict(annotations), before=data["rows_before"], after=len(data["timeline"]))


def summary(arm):
    metrics = {}
    for k in ("tokens", "safety", "indexed", "storage"):
        c = Counter()
        for row in arm:
            c.update(row[k])
        metrics[k] = dict(c)
    times = defaultdict(list)
    groups = defaultdict(Counter)
    for row in arm:
        for k, values in row["latency"].items():
            times[k].extend(values)
        for score in row["score"]:
            for group in (score["group"], "all"):
                groups[group].update({k: v for k, v in score.items() if k != "group"})
                groups[group]["n"] += 1
    metrics["latency"] = {k: [len(v), round(statistics.median(v), 2), round(sorted(v)[math.ceil(.95*len(v))-1], 2)]
                          for k, v in times.items()}
    metrics["groups"] = {k: dict(v) for k, v in groups.items()}
    return metrics


if __name__ == "__main__":
    profiles = json.loads((ROOT / "profiles.json").read_text())
    directory = Path(sys.argv[1])
    all_rows = {}
    for name in ARMS:
        samples = []
        for n, fields in enumerate(profiles):
            with gzip.open(directory / f"bench-{name}-{n}.json.gz") as stream:
                raw = json.load(stream)
            assert (name, n) == (raw["arm"], raw["profile"])
            samples.append(one(raw, fields))
        all_rows[name] = samples
    print(json.dumps(dict(arms={a: summary(b) for a, b in all_rows.items()}, profiles=all_rows), indent=1))
