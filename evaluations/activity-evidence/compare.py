"""Expose fresh contrast pairs to one runtime checkout. Run on each revision in isolation."""
import argparse
import hashlib
import importlib.util
import json
import math
import os
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SPEC = importlib.util.spec_from_file_location("activities", HERE.parent / "semantic-activities/compare.py")
study = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(study)
FILES = {
    "actor.json": "1c179add2b23d485a5d766bed186fd95304d26352d0f8289baec663956816ed6",
    "fact.json": "c48dc7dfa703f7dac09a9870c3f29c47122478ae9dce95c499912fc0f0781bfa",
    "relations.json": "027e9e58adcd7b274a889bd08947e21c21a2df28b0cd4c0a9cfbd0229b544ffe"
}
STATES = {"use": "pattern", "stop": "stopped", "switch": "changed"}


def inputs(name):
    raw = (HERE / name).read_bytes()
    if hashlib.sha256(raw).hexdigest() != FILES[name]:
        raise ValueError("Inputs changed")
    return json.loads(raw)


def histories(name):
    """Give both members of each pair the same controlled prior history, without sending labels."""
    rows = inputs(name)
    if len(rows) != 72:
        raise ValueError("Expected 36 activity pairs")
    for i in range(0, len(rows), 2):
        yes, no = rows[i:i + 2]
        ref = yes["report"]
        if not ref or no["report"] is not None:
            raise ValueError("Positive then negative required")
        han = name == "fact.json"
        item = ref["value"] if ref["mode"] != "switch" else ("旧工具" if han else "another tool")
        topic = ref["purpose"]
        opening = f"我用{item}来{topic}。" if han else f"I used {item} for {topic}."
        anchor = dict(purpose=topic, action="用" if han else "used", value=item, mode="use")
        for case in (yes, no):
            yield {"id": case["id"], "turns": [opening, case["text"]], "reports": [anchor, case["report"]],
                   "expected": STATES[ref["mode"]] if case["report"] else "none"}


def summarize(rows, arm):
    result = study.summarize(rows, arm)
    targets = Counter(row[arm]["scores"][1].split(":")[0] for row in rows)
    result["target_only"] = dict(targets)
    result["exact_anchor"] = sum(row[arm]["scores"][0] == "exact" for row in rows)
    result["exact_contrast"] = sum(a[arm]["scores"][1] == "exact" and b[arm]["scores"][1] == "abstain"
                                   for a, b in zip(rows[::2], rows[1::2], strict=True))
    return result


def relations(provider):
    from membrain.experience_comparisons import pairs

    trials = inputs("relations.json")
    if len(trials) != 60:
        raise ValueError("Expected 60 task triples")
    results, summary = [], {}
    for i, row in enumerate(trials):
        for key in ("same", "other"):
            left, right = row["purpose"].casefold(), row[key].casefold()
            groups = {0: ("scope", left, ()), 1: ("scope", right, ())}
            record = {"id": row["id"], "kind": key}
            for arm in (study.ARMS if i % 2 else study.ARMS[::-1]):
                provider.activity_inference = arm == "semantic"
                before = time.perf_counter_ns()
                hit = bool(pairs(provider, groups))
                elapsed = (time.perf_counter_ns() - before) / 1e6
                if provider.failed:
                    raise RuntimeError("Encoder failure")
                record[arm] = {"hit": hit, "ms": round(elapsed, 3)}
            results.append(record)
    for arm in study.ARMS:
        times = sorted(t[arm]["ms"] for t in results)
        summary[arm] = {k: sum(t[arm]["hit"] for t in results if t["kind"] == k) for k in ("same", "other")}
        summary[arm].update(median_ms=round(statistics.median(times), 3), p95_ms=times[math.ceil(.95 * len(times)) - 1])
    return results, summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, default=Path.home() / ".cache/membrain/eval-embedding-model")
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
        raise RuntimeError("Wrong checkout")
    model = local_embeddings.installed(args.model)
    for name, (sha, _) in local_embeddings.FILES.items():
        with (model / name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != sha:
                raise RuntimeError("Unexpected E5 model")

    class Checked(local_embeddings.LocalEmbeddingProvider):
        failed = False

        def __call__(self, request):
            try:
                return super().__call__(request)
            except Exception:
                self.failed = True
                raise

    result = {"build": build_identity.BUILD_ID, "model": local_embeddings.SPACE.descriptor(),
              "inputs": FILES, "cases": {}, "summary": {}}
    with Checked(model) as provider, study.review.isolated_database() as database:
        if not provider.warm_up():
            raise RuntimeError("Encoder unavailable")
        service = MemoryService(database, embedding_provider=provider)
        study.run_cases(service, [{"id": "warm", "text": "The sun was out. I used a brush for painting fences.",
                                   "report": None}], study.ARMS)
        for name in ("actor.json", "fact.json"):
            rows = study.run_cases(service, histories(name), study.ARMS)
            result["cases"][name] = rows
            result["summary"][name] = {arm: summarize(rows, arm) for arm in study.ARMS}
        rows = sum(result["cases"].values(), [])
        result["summary"]["total"] = {arm: summarize(rows, arm) for arm in study.ARMS}
        if not result["summary"]["total"]["semantic"]["inference_calls"]:
            raise RuntimeError("No local inference")
        result["pairs"], result["summary"]["relations"] = relations(provider)
    if build_identity.manifest_digest(build_identity.package_manifest(package, ROOT)) != result["build"]:
        raise RuntimeError("Build changed")
    with args.output.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(result, separators=(",", ":")) + "\n")
    print(result["build"], result["summary"]["total"], result["summary"]["relations"])


if __name__ == "__main__":
    main()
