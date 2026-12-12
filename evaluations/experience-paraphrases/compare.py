"""Compare cues alone and automatic indexing for the same two known timeline hits.

From the checkout: .venv/bin/python -B /scratch/compare.py heldout.json results.json
Scores structured outputs, not retrieval quality. A possible state is a hypothesis.
Literal-only is a view of the automatic response, not a separate performance run.
"""
import hashlib
import json
import math
import os
import socket
import statistics
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

ROOT = Path.cwd()
CACHE = Path.home() / ".cache/membrain/eval-embedding-model"
ARMS = ("cue_only", "automatic")
STATES = {"pattern", "changed", "stopped", "uncertain", "exception"}
WARM = 5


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


def seed(service, turns, arm):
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
        entry = {"id": message["id"], "cues": ["user routine"]}
        if arm == "cue_only":
            entry["experience"] = None
        cues.append(entry)
    saved = host.consolidate(client, cues, handed_out=session)
    if saved.get("indexed") != 2 or saved["skipped"] or saved["remaining"]:
        raise RuntimeError("Incomplete cue write")
    return brain, originals, client.write_ms, saved.get("experiences_indexed", 0)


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


def score(rows, method):
    pairs = [(row[method], row["expected"]) for row in rows]
    return {"cases": len(pairs), "matches": sum(p == y for p, y in pairs),
            "positive_matches": sum(p == y != "none" for p, y in pairs),
            "correct_rejections": sum(p == y == "none" for p, y in pairs),
            "wrong_signals": sum(p not in (y, "none") for p, y in pairs),
            "false_positives": sum(p != "none" and y == "none" for p, y in pairs),
            "abstentions_on_positives": sum(p == "none" and y != "none" for p, y in pairs)}


def stats(values):
    return {"n": len(values), "median": statistics.median(values),
            "p95": sorted(values)[math.ceil(len(values) * .95) - 1]}


def compare(service, cases):
    rows = []
    timings = {arm: {"write_ms": [], "first_ms": [], "warm_ms": []} for arm in ARMS}
    for index, case in enumerate(cases):
        order = ARMS if index % 2 == 0 else ARMS[::-1]
        pair = {arm: seed(service, case["turns"], arm) for arm in order}
        first = {}
        for repeat in range(WARM + 1):
            for arm in (order if repeat % 2 == 0 else order[::-1]):
                brain, originals, _, _ = pair[arm]
                ids = list(originals)
                start = time.perf_counter_ns()
                page = service.timeline(brain.principal, brain.brain, event_ids=ids, experiences=True)
                elapsed = (time.perf_counter_ns() - start) / 1e6
                timings[arm]["warm_ms" if repeat else "first_ms"].append(elapsed)
                if not repeat:
                    first[arm] = page
                elif page != first[arm]:
                    raise RuntimeError(f"Unstable timeline for case {index + 1} in {arm}")
        row = {"id": case["id"], "expected": case["expected"]}
        for arm, (_, originals, write_ms, indexed) in pair.items():
            timings[arm]["write_ms"].append(write_ms)
            states, possible = validate(first[arm], originals)
            row[arm] = prediction(states + possible)
            if arm == "automatic":
                row.update(literal_only=prediction(states), hypotheses_only=prediction(possible),
                           indexed=indexed, verified_refs=2 * (len(states) + len(possible)))
            elif indexed or states or possible:
                raise RuntimeError("Control unexpectedly indexed or returned experiences")
        rows.append(row)
    summary = {key: score(rows, key) for key in (*ARMS, "literal_only", "hypotheses_only")}
    for arm in ARMS:
        summary[arm].update({key: stats(values) for key, values in timings[arm].items()})
    return {"summary": summary, "cases": rows}


def isolated(cases):
    os.environ.update(MEMBRAIN_SEMANTIC="0", PYTHON_DOTENV_DISABLED="1")
    sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
    from membrain import build_identity, desktop, embedded_database, local_embeddings, local_profile
    from membrain.service import MemoryService
    from membrain.storage import Database

    package = ROOT / "src/membrain"
    if Path(build_identity.__file__).resolve().parent != package.resolve():
        raise RuntimeError("Imported a runtime from outside the checkout")
    model = local_embeddings.installed(CACHE)
    if not model:
        raise RuntimeError("Pinned local model is missing")
    for name, (expected, _) in local_embeddings.FILES.items():
        with (model / name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise RuntimeError("Local model checksum mismatch")
    with local_embeddings.LocalEmbeddingProvider(model) as provider:
        if not provider.warm_up():
            raise RuntimeError("Local embedding warmup failed")
        with tempfile.TemporaryDirectory(prefix="mb-paraphrase-") as tmp:
            root = Path(tmp) / "brain"
            with socket.socket() as api, socket.socket() as db:
                api.bind(("127.0.0.1", 0))
                db.bind(("127.0.0.1", 0))
                ports = api.getsockname()[1], db.getsockname()[1]
            profile = local_profile.ensure_profile(
                root, api_port=ports[0], database_port=ports[1], database_engine="embedded")
            try:
                desktop._prepare_database(profile)
                with closing(Database(profile.database_url)) as database:
                    result = compare(MemoryService(database, embedding_provider=provider), cases)
            finally:
                embedded_database.stop(local_profile.load_profile(root))
    build = build_identity.manifest_digest(build_identity.package_manifest(package, ROOT))
    if build != build_identity.BUILD_ID:
        raise RuntimeError("Runtime changed during measurement")
    return {"build": build, "model": local_embeddings.SPACE.descriptor(),
            "warm_reads_per_case": WARM, **result}


if __name__ == "__main__":
    source, output = map(Path, sys.argv[1:])
    if output.exists():
        raise FileExistsError(output)
    data = source.read_bytes()
    cases = json.loads(data)
    if not cases or len({case["id"] for case in cases}) != len(cases):
        raise ValueError("Expected nonempty cases with unique IDs")
    for case in cases:
        if (case["expected"] not in STATES | {"none"} or len(case["turns"]) != 2
                or not all(isinstance(t, str) and t.strip() for t in case["turns"])):
            raise ValueError("Expected two raw messages and a valid state")
    result = {"input_sha256": hashlib.sha256(data).hexdigest(), **isolated(cases)}
    with output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2)
    print(json.dumps(result["summary"]))
