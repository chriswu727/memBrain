"""Freeze bench step 1: write ``bench/manifest.json`` from the two dataset files and ``authored_probes.json``.

    uv run python bench/build_manifest.py --data DATA_DIR           # writes the manifest (refuses to overwrite)
    uv run python bench/build_manifest.py --data DATA_DIR --check   # rebuilds and compares with the frozen one

``DATA_DIR`` holds ``locomo10.json`` and ``longmemeval_s_cleaned.json`` (URLs in ``common.DATASETS``). The manifest
is written once, before the first run; ``run_step1.py`` checks it before it stores anything.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import common


def manifest(data: Path) -> dict:
    from membrain import local_embeddings

    lme, locomo = common.load(data)
    plan = common.build(lme, locomo)
    core = common.core_messages(plan["questions"])
    items = []
    for question in plan["questions"]:
        turns = common.core_turns(question)
        evidence = [turn for turn in turns if turn["evidence"]]
        items.append({"id": question["id"], "kind": question["kind"], "source": question["source"],
                      "authored": question["authored"], "question_type": question["item"]["question_type"],
                      "answer_sessions": len(question["item"]["answer_session_ids"]), "stored_turns": len(turns),
                      "evidence_turns": len(evidence), "evidence_roles": sorted({turn["role"] for turn in evidence})})
    marks = [phrase for question in plan["questions"] for phrase in question.get("suggested", [])]
    everything = core + plan["distractors"] + plan["write_probes"]
    for question in plan["questions"]:
        for phrase in question.get("suggested", []):
            holders = [message for message in everything if phrase.lower() in message["text"].lower()]
            if len(holders) != 1 or holders[0]["role"] != "assistant" or holders[0].get("question") != question["id"]:
                raise SystemExit(f"The suggested phrase {phrase!r} is not unique to its assistant turn.")
    return {
        "name": "membrain-bench-step1",
        "product_commit": common.product_commit(),
        "datasets": {name: {"sha256": common.file_digest(Path(data) / name), "bytes": (Path(data) / name).stat().st_size,
                            "url": url} for name, url in common.DATASETS.items()},
        "authored_probes": {"file": "bench/authored_probes.json",
                            "sha256": common.file_digest(common.BENCH / "authored_probes.json"),
                            "suggested_phrases": marks},
        "embedding_model": {"model": local_embeddings.MODEL, "repository": local_embeddings.REPOSITORY,
                            "revision": local_embeddings.REVISION},
        "questions": {
            "count": len(items),
            "per_kind": {kind: sum(item["kind"] == kind for item in items) for kind in common.KINDS},
            "selection": (
                "LongMemEval questions in the seeded order of evaluations/longmemeval/evidence_recall.py (seed "
                "20261112), from position 15 of each type on (positions 0-14 were used before), skipping a question "
                "whose answer sessions an earlier choice already uses. update = knowledge-update, time = "
                "temporal-reasoning, multi-session = multi-session (15 each). who-said-it = the first 8 "
                "single-session-assistant questions whose evidence is only in assistant turns and that are not in "
                "results-2026-11-12/assistant-set-ids.txt, plus the 7 authored probes."),
            "items": items},
        "core": {**{key: value for key, value in common.describe(core).items()},
                 "what": "Every turn of the answer sessions of the 60 questions, stored once, in question order."},
        "distractors": {
            "seed": common.DISTRACTOR_SEED,
            "source": (
                "LongMemEval-S haystack sessions that are no question's evidence session (no 'answer_*' session, and "
                "no session sharing an identifier stem with a chosen question's answer session), and every LoCoMo "
                "session. Sessions are sorted by (source, id), shuffled with the seed, and read turn by turn; a "
                "message whose whitespace-normalised words were already used (in the core or earlier) is dropped. "
                "Each size is a prefix of that stream, so 1,000 is inside 10,000 inside 100,000."),
            "candidate_sessions": plan["units"],
            "sizes": {str(size): common.describe(plan["distractors"][:size]) for size in common.SIZES}},
        "write_probes": {**common.describe(plan["write_probes"]),
                         "what": (f"The next {common.WRITE_PROBE_POOL} LongMemEval user messages of "
                                  f"{common.WRITE_PROBE_CHARACTERS[0]}-{common.WRITE_PROBE_CHARACTERS[1]} characters "
                                  "in the same stream, after the 100,000th distractor. 50 are written per run.")},
        "latency": {"queries": [name for name, _ in plan["latency"]], "warmups": [name for name, _ in plan["warmups"]],
                    "what": ("The 60 questions and 140 other LongMemEval questions (shuffled with seed+1, order "
                             "shuffled with seed+2); the 10 warm-ups are the next 10 other questions.")},
        "measurement": {"sizes": list(common.SIZES), "runs": common.RUNS, "latency_queries": common.LATENCY_QUERIES,
                        "warmups": common.WARMUPS, "write_samples": common.WRITE_SAMPLES},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--data", required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    path = common.BENCH / "manifest.json"
    built = manifest(Path(args.data))
    if args.check:
        frozen = json.loads(path.read_text(encoding="utf-8"))
        frozen.pop("frozen_at", None)
        if frozen != built:
            different = sorted(key for key in built if built[key] != frozen.get(key))
            raise SystemExit(f"The rebuilt manifest differs from the frozen one in: {different}")
        print("manifest matches:", path)
        return
    if path.exists():
        raise SystemExit("bench/manifest.json is frozen; use --check.")
    built = {"name": built.pop("name"), "frozen_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **built}
    path.write_text(json.dumps(built, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("frozen:", path)
    print(json.dumps({key: built[key] for key in ("product_commit", "core")}, indent=2))
    for size, block in built["distractors"]["sizes"].items():
        print(size, block)
    print("questions", built["questions"]["per_kind"])


if __name__ == "__main__":
    main()
