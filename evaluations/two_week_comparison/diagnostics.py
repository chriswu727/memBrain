"""Secondary diagnostics. These do not change primary scoring or touch a running host."""
import gzip
import json
import sys
from collections import Counter
from pathlib import Path

from cases import cases
from score import ARMS, ROOT, normalize, tok

profiles = json.loads((ROOT / "profiles.json").read_text())


def explain(raw, fields):
    rows, _, tests = cases(fields)
    source = {k: normalize(v["text"]) for k, v in rows.items()}
    result = Counter()
    for task, q in zip(tests, raw["probes"], strict=True):
        content = "\n".join([q["open"], q["auto"], q["found"]["context"], q["extra"].get("context", "")])
        lines = [normalize(line) for line in content.splitlines()]
        text = normalize(content)
        if task["group"] == "note":
            superseded = [line for line in lines if normalize(task["avoid"][0]) in line]
            result["marked_or_absent"] += int(all("superseded" in line for line in superseded)
                                              and normalize(task["required"][0]) in text)
            result["old_present"] += int(bool(superseded))
        if task["group"] == "ownership":
            result["also_cousin"] += int(source["other"] in text)
        if task["group"] == "effects":
            result["both_results"] += int(all(source[k] in text for k in ("positive", "negative")))
            result["benefit_without_downside"] += int(source["positive"] in text and source["negative"] not in text)
        if task["group"] == "priority":
            result["clarification"] += int(source["clarify"] in text)
        if task["transfer"]:
            result["extra_output"] += tok(q["extra"]) if q["extra"] else 0
            result["decision_without_search"] += int(all(normalize(t) in normalize(q["extra"].get("context", ""))
                                                          for t in task["required"]))
            result["transfer_both_groups"] += int(source["why1"] in text and source["positive"] in text)
    for label, key in (("erased", "Velvet Comet"), ("suppressed", "Orchid Lanternfish"),
                       ("cost", rows["negative"]["text"])):
        result[label+"_in_later_recall"] += int(normalize(key) in normalize(" ".join(raw["after"])))
    result["event_bytes"] = raw["loaded"]["memory_events"][1]
    result["cue_bytes"] = raw["loaded"]["memory_message_cues"][1]
    return result


if __name__ == "__main__":
    output = {}
    for arm in ARMS:
        total = Counter()
        for i, fields in enumerate(profiles):
            with gzip.open(Path(sys.argv[1]) / f"bench-{arm}-{i}.json.gz") as stream:
                total.update(explain(json.load(stream), fields))
        output[arm] = dict(total)
    print(json.dumps(output, indent=2))
