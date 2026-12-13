"""Compare E5 with and without a separate purpose encoder on two known timeline hits.

Run from a frozen checkout. Neither arm sees purpose labels or receives annotations.
First read is per brain. Models are not prewarmed. Repeated reads exclude writes and
validation. A possible state remains a hypothesis, not an assertion about the user.
"""
import argparse
import hashlib
import json
import math
import os
import resource
import shutil
import socket
import statistics
import sys
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path

ROOT = Path.cwd()
ARMS = ("e5", "classifier")
STATES = {"pattern", "changed", "stopped", "uncertain", "exception"}
WARM = 3


class Pending:
    """Call the local service through the same three operations as a stateful host tool."""

    def __init__(self, brain):
        self.args = (brain.service, brain.principal, brain.brain)
        self.batch = None
        self.write_ms = None

    def relationship_boundaries(self):
        from membrain.relationship import relationship_boundaries

        return relationship_boundaries(*self.args)

    def pending_message_cues(self, **options):
        from membrain.message_cues import pending

        result = pending(*self.args, **options)
        if options.get("whole_conversations"):
            self.batch = result["items"]
        return result

    def write_message_cues(self, items, **options):
        from membrain.message_cues import write

        start = time.perf_counter_ns()
        result = write(*self.args, items, **options)
        self.write_ms = (time.perf_counter_ns() - start) / 1e6
        if result["embedded"] != 2:
            raise RuntimeError("Both cues must be embedded locally")
        return result


def seed(service, turns):
    from test_timeline import Brain

    from membrain import host
    from membrain.helpers import Principal, uid

    brain = Brain(service, Principal(uid(), uid()))
    client, session, originals = Pending(brain), {}, {}
    for n, text in enumerate(turns, 1):
        chat = f"day-{n}"
        event = brain.say(text, conversation=chat)
        originals[event] = (None, chat, text)
    batch = host.consolidate(client, handed_out=session)
    if [message["text"] for message in batch.get("messages", [])] != turns:
        raise RuntimeError("Host did not receive both user statements intact")
    if [m["event_id"] for m in client.batch] != list(originals) or len(originals) != 2:
        raise RuntimeError("Batch does not match the recorded pair")
    cues = []
    for message, item in zip(batch["messages"], client.batch, strict=True):
        event = item["event_id"]
        _, chat, text = originals[event]
        if item["conversation_id"] != chat or item["text"] != text or message["id"] != item["sequence"]:
            raise RuntimeError("Wrong source in batch")
        originals[event] = (item["sequence"], chat, text)
        cues.append({"id": message["id"], "cues": ["user routine"]})
    saved = host.consolidate(client, cues, handed_out=session)
    if saved.get("indexed") != 2 or saved["skipped"] or saved["remaining"]:
        raise RuntimeError("Incomplete cue write")
    return brain, originals, client.write_ms, saved["experiences_indexed"]


def validate(page, originals):
    """Check exact ownership of each quote, including its unmodified Unicode offsets."""
    from membrain.choices import report

    items = page["items"]
    if not page["complete"] or len(items) != 2 or {m["event_id"] for m in items} != originals.keys():
        raise RuntimeError("Lost or substituted original messages")
    for m in items:
        if m["actor_role"] != "user" or (m["sequence"], m["conversation_id"], m["text"]) != originals[m["event_id"]]:
            raise RuntimeError("Original message changed")
    states, possible = [], []
    for key, field, values in (("experience_histories", "state", states),
                               ("experience_comparisons", "possible_state", possible)):
        for group in page.get(key, []):
            refs = group["sources"]
            if len(refs) != 2 or {r["event_id"] for r in refs} != originals.keys():
                raise RuntimeError("Both sources must be visible once")
            if group[field] not in STATES or ("state" in group) != (field == "state"):
                raise RuntimeError("Invalid state or unlabeled hypothesis")
            values.append(group[field])
            for ref in refs:
                seq, _, text = originals[ref["event_id"]]
                parsed = report(text)  # Validation only. The caller supplies no interpretation.
                if (ref.get("automatic") is not True or ref["sequence"] != seq or ref["revision"] != 1
                        or not parsed or parsed["mode"] != ref["mode"]):
                    raise RuntimeError("Incorrect source, revision or mode")
                spans = []
                for name in ("action", "purpose", "value"):
                    left, right = ref[name]
                    if (type(left) is not int or type(right) is not int or not 0 <= left < right <= len(text)
                            or text[left:right] != parsed[name] or text.find(parsed[name]) != left
                            or text.find(parsed[name], left + 1) >= 0
                            or any(a < right and b > left for a, b in spans)):
                        raise RuntimeError("Incorrect source span")
                    spans.append((left, right))
    return states, possible


def prediction(values):
    return "none" if not values else values[0] if len(values) == 1 else "multiple"


def stats(values):
    return {"n": len(values), "median": statistics.median(values),
            "p95": sorted(values)[math.ceil(len(values) * .95) - 1]}


def counts(rows, arm):
    pairs = [(r[arm]["prediction"], r["expected"]) for r in rows]
    return {"cases": len(rows), "exact": sum(p == y for p, y in pairs),
            "positives": sum(y != "none" for p, y in pairs),
            "positive_matches": sum(p == y != "none" for p, y in pairs),
            "false_positives": sum(p != "none" and y == "none" for p, y in pairs),
            "wrong_state": sum(p != y and "none" not in (p, y) for p, y in pairs),
            "missed": sum(p == "none" and y != "none" for p, y in pairs),
            "switches": sum(y == "changed" for p, y in pairs),
            "switch_hits": sum(p == y == "changed" for p, y in pairs),
            "false_switches": sum(p == "changed" and y != "changed" for p, y in pairs)}


def summarize(rows, arm):
    data = [row[arm] for row in rows]
    decisions = [(row[arm]["purpose_match"], row["expected"] != "none") for row in rows]
    return {**counts(rows, arm),
            "raw_id_hits": sum(r["raw_hits"] for r in data), "raw_id_total": 2 * len(rows),
            "pairs_with_both_ids": sum(r["raw_hits"] == 2 for r in data),
            "extracted": sum(r["indexed"] for r in data),
            "conditional_on_both_indexed": counts([r for r in rows if r[arm]["indexed"] == 2], arm),
            "reference_purposes": {"matches": sum(p == y for p, y in decisions),
                                   "tp": sum(p and y for p, y in decisions),
                                   "fp": sum(p and not y for p, y in decisions),
                                   "tn": sum(not p and not y for p, y in decisions),
                                   "fn": sum(not p and y for p, y in decisions)},
            "initial_write_ms": data[0]["write_ms"], "initial_read_ms": data[0]["first_ms"],
            "write_ms": stats([r["write_ms"] for r in data]),
            "first_ms": stats([r["first_ms"] for r in data]),
            "warm_ms": stats([ms for r in data for ms in r["warm_ms"]]),
            "purpose_ms": stats([r["purpose_ms"] for r in data])}


def automatic(services, turns, order):
    pair = {arm: seed(services[arm], turns) for arm in order}
    first, data = {}, {}
    for repeat in range(WARM + 1):
        for arm in (order if repeat % 2 == 0 else order[::-1]):
            brain, originals, write_ms, indexed = pair[arm]
            ids = list(originals)
            start = time.perf_counter_ns()
            page = brain.service.timeline(brain.principal, brain.brain, event_ids=ids, experiences=True)
            elapsed = (time.perf_counter_ns() - start) / 1e6
            if repeat == 0:
                first[arm] = page
                data[arm] = {"write_ms": write_ms, "first_ms": elapsed, "warm_ms": [], "indexed": indexed}
            else:
                if page != first[arm]:
                    raise RuntimeError("Unstable timeline")
                data[arm]["warm_ms"].append(elapsed)
    for arm in order:
        states, possible = validate(first[arm], pair[arm][1])
        data[arm].update(raw_hits=len(first[arm]["items"]), literal=prediction(states),
                         hypothesis=prediction(possible), prediction=prediction(states + possible))
    if data["e5"]["indexed"] != data["classifier"]["indexed"]:
        raise RuntimeError("Extraction differs between arms")
    return data


def compare(database, providers, cases):
    from membrain.experience_comparisons import pairs
    from membrain.service import MemoryService

    services = {arm: MemoryService(database, embedding_provider=p) for arm, p in providers.items()}
    rows = []
    for i, case in enumerate(cases):
        order = ARMS if i % 2 == 0 else ARMS[::-1]
        data = automatic(services, case["turns"], order)
        rows.append({"id": case["id"], "expected": case["expected"], **data})

    # Independent binary diagnostic on literal reference purposes. No parser or history state.
    scope = ("user", None, "main")
    for i, (row, case) in enumerate(zip(rows, cases, strict=True)):
        groups = {str(n): (scope, purpose.casefold(), []) for n, purpose in enumerate(case["purposes"])}
        for arm in (ARMS if i % 2 == 0 else ARMS[::-1]):
            start = time.perf_counter_ns()
            result = pairs(providers[arm], groups)
            elapsed = (time.perf_counter_ns() - start) / 1e6
            row[arm].update(purpose_match=bool(result), purpose_ms=elapsed)
    encoder = providers["classifier"].purpose_encoder
    if encoder._runtime is None or encoder._failed:
        raise RuntimeError("The purpose encoder did not load")
    return {"summary": {arm: summarize(rows, arm) for arm in ARMS}, "cases": rows}


@contextmanager
def isolated_database():
    from membrain import desktop, embedded_database, local_profile
    from membrain.storage import Database

    tmp = Path(tempfile.mkdtemp(prefix="mb-purpose-"))
    root = tmp / "brain"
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
        shutil.rmtree(tmp)  # Only after a successful stop of this benchmark's cluster.


def digest_files(root, paths):
    result = {}
    for path in sorted(paths):
        with path.open("rb") as stream:
            result[path.relative_to(root).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
    return result


def run(args, cases):
    os.environ.update(MEMBRAIN_SEMANTIC="0", PYTHON_DOTENV_DISABLED="1")
    sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
    from membrain import build_identity, local_embeddings
    from membrain.local_embeddings import LocalEmbeddingProvider

    package = ROOT / "src/membrain"
    if Path(build_identity.__file__).resolve().parent != package.resolve():
        raise RuntimeError("Imported a runtime from outside the checkout")
    model = local_embeddings.installed(args.model) or args.model
    expected = {name: sha for name, (sha, _) in local_embeddings.FILES.items()}
    if digest_files(model, [model / name for name in expected]) != expected:
        raise RuntimeError("E5 checksum mismatch")
    purpose = args.purpose_model
    from membrain.purpose_assets import FILES

    hashes = digest_files(purpose, [purpose / name for name in FILES])
    if hashes != {name: sha for name, (_, _, sha) in FILES.items()}:
        raise RuntimeError("Purpose model checksum mismatch")
    with LocalEmbeddingProvider(model) as base, LocalEmbeddingProvider(model, purpose_directory=purpose) as candidate:
        if base.purpose_encoder is not None or candidate.purpose_encoder is None:
            raise RuntimeError("Expected only the candidate to have an active purpose encoder")
        with isolated_database() as database:
            result = compare(database, {"e5": base, "classifier": candidate}, cases)
    build = build_identity.manifest_digest(build_identity.package_manifest(package, ROOT))
    if build != build_identity.BUILD_ID:
        raise RuntimeError("Runtime changed during measurement")
    return {"peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss, "build": build, "model": local_embeddings.SPACE.descriptor(), "purpose_files_sha256": hashes,
            "warm_reads_per_case": WARM, **result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("--cases", "--model", "--purpose-model", "--output"):
        parser.add_argument(flag, type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    data = args.cases.read_bytes()
    cases = json.loads(data)
    if not cases or len({case["id"] for case in cases}) != len(cases):
        raise ValueError("Expected nonempty cases with unique IDs")
    for case in cases:
        if (case["expected"] not in STATES | {"none"} or len(case["turns"]) != 2
                or len(case["purposes"]) != 2
                or not all(p and t.count(p) == 1 for t, p in zip(case["turns"], case["purposes"], strict=True))):
            raise ValueError("Expected two statements with unique, literal purpose quotes and a valid state")
    result = {"input_sha256": hashlib.sha256(data).hexdigest(), **run(args, cases)}
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2)
    print(json.dumps(result["summary"]))


if __name__ == "__main__":
    main()
