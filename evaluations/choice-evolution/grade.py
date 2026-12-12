"""Grade only visible host hints. Do not treat unannotated raw text as a wrong answer."""
import json
import statistics
import sys
from collections import Counter
from pathlib import Path

HINTS = {"pattern": "possible pattern only", "changed": "user explicitly switched",
         "stopped": "user explicitly stopped", "uncertain": "choices differ"}


def observed(case, arm):
    output = case[arm]
    signals = []
    expected_turns = list(range(1, len(case["turns"]) + 1))
    assert output["complete"] and output["coverage"]["rendered_turns"] == expected_turns
    assert output["coverage"]["source_turns"] == expected_turns
    assert [row["text"] for row in case["raw"]] == case["turns"]
    for item in output["items"]:
        key = item["event_id"]
        line, = [line for line in output["lines"] if f"(id: {key})" in line]
        for state, label in HINTS.items():
            if label not in line:
                continue
            history = item.get("choice_evolution")
            if history:
                assert history["state"] == state
            sources = history["sources"] if history else item["statement_sources"]
            assert len({ref["event_id"] for ref in sources}) >= 2
            for ref in sources:
                assert case["message_to_turn"][ref["event_id"]] == case["note_to_turn"][ref["note_id"]]
            text = case["turns"][case["note_to_turn"][key] - 1]
            signals.append((state, text))
    if len(signals) > 1:
        return "multiple", ""
    return signals[0] if signals else ("none", "")


def score(result):
    summary = {}
    for arm in ("baseline", "current"):
        counts, hits, total = Counter(), Counter(), Counter()
        sizes, rows = [], []
        for case in result["cases"]:
            state, text = observed(case, arm)
            expected = case["expected"]
            ok = state == expected and (not case["value"] or case["value"].casefold() in text.casefold())
            # Also report a generous score for older generic warnings on conflicting evidence.
            generic = "wording differs across notes" in case[arm]["rendered"]
            fallback = state == "none" and expected == "uncertain" and generic
            counts["correct"] += int(ok)
            counts["with_generic_caution"] += int(ok or fallback)
            counts["unsupported_state"] += int(not ok and state != "none")
            counts["miss"] += int(not ok and state == "none")
            sizes.append(len(case[arm]["rendered"]))
            hits[expected] += int(ok)
            total[expected] += 1
            rows.append([case["id"], expected, state, ok, generic, len(case[arm]["rendered"])])
        summary[arm] = {**counts, "mean_chars": statistics.mean(sizes),
                        "classes": {k: [hits[k], total[k]] for k in total}, "cases": rows}
    return summary


if __name__ == "__main__":
    print(json.dumps(score(json.loads(Path(sys.argv[1]).read_text())), indent=2))
