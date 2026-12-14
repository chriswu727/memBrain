"""Measure structural coverage and overreach with the same synthetic data and local E5.

Every message gets the same nonempty retrieval cue. Blind confirmation is a stress test:
it accepts every offered candidate without reading its meaning. Only the optional gold
diagnostic sends reference annotations. Timeline reads use known IDs, not a search.
"""
import argparse
import hashlib
import json
import math
import os
import shutil
import socket
import statistics
import sys
import tempfile
import time
from contextlib import closing, contextmanager
from functools import partial
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FIELDS = ("purpose", "action", "value")
ARMS = ("cue_only", "blind_confirm")


@contextmanager
def isolated_database():
    from membrain import desktop, embedded_database, local_profile
    from membrain.storage import Database

    folder = Path(tempfile.mkdtemp(prefix="mb-activity-review-"))
    root = folder / "brain"
    profile = None
    try:
        with socket.socket() as api, socket.socket() as db:
            api.bind(("127.0.0.1", 0))
            db.bind(("127.0.0.1", 0))
            ports = api.getsockname()[1], db.getsockname()[1]
        profile = local_profile.ensure_profile(
            root, api_port=ports[0], database_port=ports[1], database_engine="embedded")
        desktop._prepare_database(profile)
        with closing(Database(profile.database_url)) as database:
            yield database
    finally:
        if profile is not None:
            embedded_database.stop(local_profile.load_profile(root))
        shutil.rmtree(folder)  # Only this run's cluster, after a successful stop.


def decode(text, experience):
    if not experience:
        return None
    report, spans = {"mode": experience["mode"]}, []
    for field in FIELDS:
        left, right = experience[field]
        if (type(left) is not int or type(right) is not int or not 0 <= left < right <= len(text)
                or any(left < b and right > a for a, b in spans)):
            raise RuntimeError("Invalid or overlapping evidence offsets")
        report[field] = text[left:right]
        spans.append((left, right))
    return report


def inspect_result(brain, originals, saved, read_hints=None):
    """Score persisted spans independently of whether there was enough evidence for a hint."""
    with brain.service.database.transaction(brain.principal) as conn:
        rows = conn.execute(
            "SELECT event_id, event_revision, experience, embedding IS NOT NULL AS embedded "
            "FROM memory_message_cues WHERE brain_id=%s", (brain.brain,)).fetchall()
    stored = {r["event_id"]: r["experience"] for r in rows}
    if stored.keys() != originals.keys() or not all(r["event_revision"] == 1 and r["embedded"] for r in rows):
        raise RuntimeError("Missing, unembedded or mismatched cues")
    if saved.get("experiences_indexed", 0) != sum(bool(value) for value in stored.values()):
        raise RuntimeError("Experience write count mismatch")

    page = brain.timeline(event_ids=list(originals), experiences=True)
    if not page["complete"] or len(page["items"]) != len(originals):
        raise RuntimeError("Incomplete timeline")
    if {m["event_id"]: m["text"] for m in page["items"] if m["actor_role"] == "user"} != originals:
        raise RuntimeError("Original messages changed")
    reports = [decode(text, stored[event]) for event, text in originals.items()]
    return reports, (read_hints or pair_hints)(page, originals, stored)


def pair_hints(page, originals, stored):
    states = {}
    for key, field in (("experience_histories", "state"), ("experience_comparisons", "possible_state")):
        for group in page.get(key, []):
            refs = group["sources"]
            if states or len(refs) != 2 or {r["event_id"] for r in refs} != originals.keys():
                raise RuntimeError("Unexpected hint or missing source")
            for ref in refs:
                indexed = stored[ref["event_id"]]
                if ref["revision"] != 1 or any(ref[name] != indexed[name] for name in (*FIELDS, "mode")):
                    raise RuntimeError("Hint does not match stored evidence")
            states[field] = group[field]
    return states


def exercise(service, turns, arm, gold=None, *, read_hints=None):
    from test_timeline import Brain

    from membrain import host, message_cues, relationship
    from membrain.helpers import Principal, uid

    brain = Brain(service, Principal(uid(), uid()))
    originals = {brain.say(text, conversation=f"day-{i}"): text for i, text in enumerate(turns)}
    args = service, brain.principal, brain.brain
    client = SimpleNamespace(
        relationship_boundaries=partial(relationship.relationship_boundaries, *args),
        pending_message_cues=partial(message_cues.pending, *args),
        write_message_cues=partial(message_cues.write, *args))
    session = {}
    start = time.perf_counter_ns()
    messages = host.consolidate(client, handed_out=session)["messages"]
    if [m["text"] for m in messages] != turns:
        raise RuntimeError("Host did not see the complete messages in order")
    entries = []
    for i, message in enumerate(messages):
        entry = {"id": message["id"], "cues": ["user routine"]}
        if arm == "blind_confirm" and message.get("candidate"):
            entry["experience"] = "confirm"
        elif arm == "gold":
            entry["experience"] = gold[i]
        entries.append(entry)
    saved = host.consolidate(client, entries, handed_out=session)
    elapsed = (time.perf_counter_ns() - start) / 1e6
    if saved.get("indexed") != len(turns) or saved["skipped"] or saved["remaining"]:
        raise RuntimeError("Incomplete cue write")
    reports, states = inspect_result(brain, originals, saved, read_hints)
    offered = [i for i, m in enumerate(messages) if m.get("candidate")]
    return reports, states, offered, elapsed


def verdict(actual, reference):
    if reference is None:
        return "extra" if actual else "abstain"
    if actual is None:
        return "miss"
    differing = [key for key in (*FIELDS, "mode") if actual[key] != reference[key]]
    return "wrong:" + ",".join(differing) if differing else "exact"


def summary(rows, arm):
    scores = [score for row in rows for score in row[arm]["scores"]]
    times = sorted(row[arm]["consolidate_ms"] for row in rows)
    result = {status: scores.count(status) for status in ("exact", "miss", "extra", "abstain")}
    result["wrong"] = sum(s.startswith("wrong:") for s in scores)
    result["indexed"] = result["exact"] + result["extra"] + result["wrong"]
    result["candidates"] = sum(len(row["offered"]) for row in rows)
    result["warm_consolidate_ms"] = {"median": statistics.median(times), "p95": times[math.ceil(.95 * len(times)) - 1]}
    if "expected" in rows[0]:
        result["pairs"] = len(rows)
        result["both_indexed"] = sum("miss" not in row[arm]["scores"] for row in rows)
        result["both_exact"] = sum(row[arm]["scores"] == ["exact", "exact"] for row in rows)
        for key in ("state", "possible_state"):
            hints = [row for row in rows if key in row[arm]]
            correct = [row for row in hints if row[arm][key] == row["expected"]]
            result[key] = {"correct": len(correct), "wrong": len(hints) - len(correct),
                           "correct_and_both_exact": sum(row[arm]["scores"] == ["exact", "exact"] for row in correct)}
    return result


def compare(service, cases, arms):
    rows = []
    for i, case in enumerate(cases):
        if "turns" in case:
            turns, labels = case["turns"], case["reports"]
            row = {"id": case["id"], "expected": case["expected"]}
        else:
            turns, labels = [case["text"]], [case["report"]]
            row = {"id": case["id"]}
        for arm in (arms if i % 2 == 0 else arms[::-1]):
            reports, states, offered, ms = exercise(service, turns, arm, labels if arm == "gold" else None)
            if row.setdefault("offered", offered) != offered:
                raise RuntimeError("Different candidate availability between arms")
            scores = [verdict(a, b) for a, b in zip(reports, labels, strict=True)]
            row[arm] = {"scores": scores, **states, "consolidate_ms": round(ms, 3)}
        rows.append(row)
    return {arm: summary(rows, arm) for arm in arms}, rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, default=Path.home() / ".cache/membrain/eval-embedding-model")
    parser.add_argument("--gold", action="store_true", help="also run the annotated diagnostic")
    parser.add_argument("--baseline", action="store_true", help="older runtime without confirmation support")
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
    arms = ("cue_only",) if args.baseline else ARMS
    if args.gold:
        arms = (*arms, "gold")
    result = {"build": build_identity.BUILD_ID, "model": local_embeddings.SPACE.descriptor(),
              "input_sha256": {}, "summary": {}, "cases": {}}

    class CheckedProvider(local_embeddings.LocalEmbeddingProvider):
        # The runtime can recover from embedding errors by omitting hints. A benchmark cannot.
        failed = False

        def __call__(self, request):
            try:
                return super().__call__(request)
            except Exception:
                self.failed = True
                raise

    with CheckedProvider(model) as provider, isolated_database() as database:
        if not provider.warm_up():
            raise RuntimeError("Local E5 failed to load")
        service = MemoryService(database, embedding_provider=provider)
        exercise(service, ["Warm up."], "cue_only")
        for name in ("heldout.json", "sealed-multi.json", "transfer.json"):
            raw = (HERE / name).read_bytes()
            cases = json.loads(raw)
            if not cases or len({case["id"] for case in cases}) != len(cases):
                raise ValueError("Expected nonempty cases with unique IDs")
            result["input_sha256"][name] = hashlib.sha256(raw).hexdigest()
            result["summary"][name], result["cases"][name] = compare(service, cases, arms)
        if provider.failed:
            raise RuntimeError("Embedding failure during measurement")
    if build_identity.manifest_digest(build_identity.package_manifest(package, ROOT)) != result["build"]:
        raise RuntimeError("Runtime changed during measurement")
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, separators=(",", ":"))
        stream.write("\n")
    print(json.dumps(result["summary"]))


if __name__ == "__main__":
    main()
