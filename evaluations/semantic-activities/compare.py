"""Compare automatic activity inference off/on in a single build with the same local E5.

Use one fresh brain per case and arm. Neither arm receives annotations. The only
response to the handout is the same generic retrieval cue on every turn. Time both
host consolidation calls, excluding ingestion, timeline inspection and grading.
"""
import argparse
import hashlib
import importlib.util
import json
import math
import os
import statistics
import sys
from collections import Counter
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
REVIEW = HERE.parent / "activity-review"
SPEC = importlib.util.spec_from_file_location("activity_review", REVIEW / "compare.py")
review = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(review)
ARMS = ("baseline", "semantic")
STATES = {"pattern", "changed", "stopped", "uncertain", "none"}
BLIND = {"english.json": 32, "chinese.json": 32, "adversarial.json": 80}
LONG = {"longitudinal.json": 12}
DEVELOPMENT = {"heldout.json": 36, "transfer.json": 24, "sealed-multi.json": 52}


def read_hints(page, originals, stored):
    """Keep every hint, including those with only a subset of the original turns."""
    items = {item["event_id"]: item for item in page["items"]}
    index = {key: i for i, key in enumerate(originals)}
    if any(items[key]["conversation_id"] != f"day-{i}" for key, i in index.items()):
        raise RuntimeError("Unexpected conversation in timeline")
    hints = []
    for field, kind in (("experience_histories", "state"), ("experience_comparisons", "possible_state")):
        for group in page.get(field, []):
            sources = []
            for ref in group["sources"]:
                event = ref["event_id"]
                if (not stored.get(event) or ref["revision"] != 1 or ref["sequence"] != items[event]["sequence"]
                        or any(ref[k] != stored[event][k] for k in (*review.FIELDS, "mode"))):
                    raise RuntimeError("Hint does not match stored evidence")
                sources.append(index[event])
            if len(sources) < 2 or sources != sorted(set(sources)):
                raise RuntimeError("Missing, repeated or out-of-order evidence")
            hints.append({kind: group[kind], "sources": sources,
                          **{k: group[k] for k in ("evolution", "resumed") if k in group}})
    return hints


def outcome(expected, hints, size):
    if expected == "none":
        return "false_hint" if hints else "withheld"
    if not hints:
        return "missing"
    if len(hints) != 1:
        return "multiple"
    hint, = hints
    if len(hint["sources"]) != size:
        return "partial"
    return "correct" if hint.get("state", hint.get("possible_state")) == expected else "wrong_state"


def summarize(rows, arm):
    scores = Counter(s.split(":")[0] for row in rows for s in row[arm]["scores"])
    times = sorted(row[arm]["consolidate_ms"] for row in rows)
    stats = {name: scores[name] for name in ("exact", "wrong", "miss", "extra", "abstain")}
    stats["turns"] = sum(scores.values())
    stats["inference_calls"] = sum(row[arm]["calls"] for row in rows)
    stats["warm_consolidate_ms"] = {"median": round(statistics.median(times), 3),
                                    "p95": times[math.ceil(.95 * len(times)) - 1]}
    groups = [row for row in rows if "expected" in row]
    if groups:
        results = Counter(row[arm]["outcome"] for row in groups)
        categories = ("correct", "missing", "partial", "wrong_state", "multiple", "false_hint", "withheld")
        stats["histories"] = {"groups": len(groups), "negatives": sum(r["expected"] == "none" for r in groups),
                              **{key: results[key] for key in categories}}
        stats["histories"]["correct_including_withheld"] = results["correct"] + results["withheld"]
        stats["histories"]["correct_and_exact"] = sum(row[arm]["correct_and_exact"] for row in groups)
        for kind in ("state", "possible_state"):
            subset = [row[arm] for row in groups if any(kind in h for h in row[arm]["hints"])]
            stats[kind] = {"groups": len(subset), "correct": sum(x["outcome"] == "correct" for x in subset),
                           "correct_and_exact": sum(x["correct_and_exact"] for x in subset),
                           "false_hint": sum(x["outcome"] == "false_hint" for x in subset)}
    return stats


def run_cases(service, cases, arms):
    provider = service.embedding_provider
    rows = []
    calls = failures = 0

    def checked_infer(*args, **kwargs):
        nonlocal calls, failures
        calls += 1
        try:
            return infer(*args, **kwargs)
        except Exception:
            failures += 1
            raise

    instrument = nullcontext()
    if "semantic" in arms:
        from membrain import activity_semantics

        infer = activity_semantics.infer
        instrument = patch.object(activity_semantics, "infer", new=checked_infer)
    with instrument:
        for i, case in enumerate(cases):
            row = {"id": case["id"]}
            if "turns" in case:
                turns, labels = case["turns"], case["reports"]
                row["expected"] = case["expected"]
                if case["expected"] not in STATES or not 2 <= len(turns) <= 5:
                    raise ValueError("Invalid history")
            else:
                turns, labels = [case["text"]], [case["report"]]
            for arm in (arms if i % 2 == 0 else arms[::-1]):
                provider.activity_inference = arm == "semantic"
                before = calls
                reports, hints, offered, ms = review.exercise(service, turns, "cue_only", read_hints=read_hints)
                if failures or provider.failed or (arm == "baseline" and calls != before):
                    raise RuntimeError("Unexpected inference or encoder failure")
                if offered != row.setdefault("offered", offered):
                    raise RuntimeError("Arms received different candidate handouts")
                scores = [review.verdict(a, b) for a, b in zip(reports, labels, strict=True)]
                result = {"scores": scores, "calls": calls - before, "consolidate_ms": round(ms, 3)}
                errors = {j: r for j, (r, s) in enumerate(zip(reports, scores, strict=True)) if r and s != "exact"}
                if errors:
                    result["unexpected_reports"] = errors
                if "expected" in row:
                    verdict = outcome(row["expected"], hints, len(turns))
                    result.update(hints=hints, outcome=verdict,
                                  correct_and_exact=verdict == "correct" and all(s == "exact" for s in scores))
                elif hints:
                    raise RuntimeError("Hint from one message")
                row[arm] = result
            rows.append(row)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, default=Path.home() / ".cache/membrain/eval-embedding-model")
    dataset = parser.add_mutually_exclusive_group()
    dataset.add_argument("--development", action="store_true", help="run only the previous development data")
    dataset.add_argument("--longitudinal", action="store_true", help="compare stop and return histories")
    dataset.add_argument("--previous", action="store_true", help="longitudinal on the prior checkout, no readout")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    os.environ.update(MEMBRAIN_SEMANTIC="0", PYTHON_DOTENV_DISABLED="1")
    sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
    from membrain import build_identity, local_embeddings
    from membrain.service import MemoryService

    package = ROOT / "src/membrain"
    if Path(build_identity.__file__).resolve().parent != package:
        raise RuntimeError("Runtime outside checkout")
    model = local_embeddings.installed(args.model) or args.model
    for name, (sha, _) in local_embeddings.FILES.items():
        with (model / name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != sha:
                raise RuntimeError("E5 file checksum mismatch")
    result = {"build": build_identity.BUILD_ID, "model": local_embeddings.SPACE.descriptor(),
              "development": args.development, "input_sha256": {}, "summary": {}, "cases": {}}

    class CheckedProvider(local_embeddings.LocalEmbeddingProvider):
        failed = False

        def __call__(self, request):
            try:
                return super().__call__(request)
            except Exception:
                self.failed = True
                raise

    folder, datasets = (REVIEW, DEVELOPMENT) if args.development else (HERE, BLIND)
    if args.longitudinal or args.previous:
        datasets = LONG
    arms = ("baseline",) if args.previous else ARMS
    with CheckedProvider(model) as provider, review.isolated_database() as database:
        if not provider.warm_up():
            raise RuntimeError("Local E5 failed to load")
        service = MemoryService(database, embedding_provider=provider)
        run_cases(service, [{"id": "warm", "text": "The sun was out. I used a brush for painting fences.",
                             "report": None}], arms)
        for name, size in datasets.items():
            raw = (folder / name).read_bytes()
            cases = json.loads(raw)
            if len(cases) != size or len({case["id"] for case in cases}) != size:
                raise ValueError(f"Unexpected size or duplicate IDs in {name}")
            result["input_sha256"][name] = hashlib.sha256(raw).hexdigest()
            rows = result["cases"][name] = run_cases(service, cases, arms)
            result["summary"][name] = {arm: summarize(rows, arm) for arm in arms}
    all_rows = [row for rows in result["cases"].values() for row in rows]
    total = result["summary"]["total"] = {arm: summarize(all_rows, arm) for arm in arms}
    if datasets != LONG and not total["semantic"]["inference_calls"]:
        raise RuntimeError("The semantic arm never invoked the classifier")
    if build_identity.manifest_digest(build_identity.package_manifest(package, ROOT)) != result["build"]:
        raise RuntimeError("Runtime changed during measurement")
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, separators=(",", ":"))
        stream.write("\n")
    print(json.dumps(result["summary"]))


if __name__ == "__main__":
    main()
