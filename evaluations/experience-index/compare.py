"""Paired timeline reads in one isolated build, conditional on supplied host annotations.

From the checkout: .venv/bin/python -B /scratch/compare.py scenarios.json result.json
Scores structured histories only. It does not test annotation generation or model answers.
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
ARMS = ("control", "treatment")
NOTE_HINTS = {"pattern": "possible pattern only", "changed": "user explicitly switched",
              "stopped": "user explicitly stopped", "uncertain": "choices differ"}
STATES = {"pattern", "changed", "stopped", "uncertain", "exception"}
WARM = 10


def timed(call, *args, **kwargs):
    start = time.perf_counter_ns()
    result = call(*args, **kwargs)
    return result, (time.perf_counter_ns() - start) / 1_000_000


def seed(service, turns, arm):
    from test_timeline import Brain

    from membrain import message_cues
    from membrain.helpers import Principal, uid

    brain = Brain(service, Principal(uid(), uid()))
    events = {}
    for number, turn in enumerate(turns, 1):
        chat = f"day-{number}"
        event = brain.say(turn["text"], conversation=chat)
        events[event] = (chat, turn)
    args = (service, brain.principal, brain.brain)
    review = message_cues.pending(*args, whole_conversations=True)
    if [entry["event_id"] for entry in review["items"]] != list(events) or len(events) != len(turns):
        raise RuntimeError("Review did not contain the original batch")
    items, originals = [], {}
    for entry in review["items"]:
        event, sequence = entry["event_id"], entry["sequence"]
        chat, turn = events[event]
        if entry["text"] != turn["text"] or entry["conversation_id"] != chat:
            raise RuntimeError("Review did not preserve the original source")
        proposal = turn["experience"] if arm == "treatment" else None
        item = {"sequence": sequence, "cues": ["user routine"]}
        if proposal:
            item["experience"] = {**proposal, **review["experience_review"]}
        items.append(item)
        originals[event] = (sequence, chat, turn["text"], proposal)
    result, elapsed = timed(message_cues.write, *args, items=items,
                            reviewed_through_sequence=review["through_sequence"])
    if result["written"] != len(items) or result["skipped"]:
        raise RuntimeError("Cue write did not cover the full batch")
    return brain, originals, elapsed


def valid_span(text, span, excerpt):
    if not isinstance(span, (tuple, list)) or len(span) != 2:
        return False
    start, end = span
    return (type(start) is int and type(end) is int and 0 <= start < end <= len(text)
            and text[start:end] == excerpt and text.count(excerpt) == 1)


def score(page, originals, expected):
    errors = set()
    messages = page["items"]
    visible = {item["event_id"]: item for item in messages}
    if not page["complete"] or len(messages) != len(originals) or visible.keys() != originals.keys():
        errors.add("message_count")
    for event, (seq, chat, text, _) in originals.items():
        item = visible.get(event, {})
        if (item.get("sequence"), item.get("conversation_id"), item.get("text")) != (seq, chat, text):
            errors.add("message_mismatch")
    histories = page.get("experience_histories", [])
    count = 0
    for history in histories:
        sources = history["sources"]
        if history["state"] not in STATES:
            errors.add("unknown_state")
        if len({s["event_id"] for s in sources}) != len(sources) or not sources:
            errors.add("source_count")
        if len(sources) != sum(bool(entry[3]) for entry in originals.values()):
            errors.add("missing_evidence")
        regular = [s for s in sources if s["mode"] != "exception"]
        start = max((i for i, s in enumerate(regular) if s["mode"] in ("stop", "switch")), default=0)
        if history["conversations"] != len(regular) - start:  # One message per conversation in this period.
            errors.add("conversation_count")
        for ref in sources:
            event = ref["event_id"]
            if event not in visible or event not in originals:
                errors.add("unknown_source")
                continue
            seq, _, text, proposal = originals[event]
            if not proposal or (ref["revision"], ref["sequence"], ref["mode"]) != (1, seq, proposal["mode"]):
                errors.add("source_mismatch")
                continue
            if not all(valid_span(text, ref.get(key), proposal[key]) for key in ("action", "purpose", "value")):
                errors.add("span_mismatch")
                continue
            count += 1
    state = "none" if not histories else histories[0]["state"] if len(histories) == 1 else "multiple"
    if state != expected:
        errors.add("state_mismatch")
    return {"state": state, "correct": not errors, "error": sorted(errors), "verified_sources": count}


def stats(values):
    return {"n": len(values), "median": statistics.median(values),
            "p95": sorted(values)[math.ceil(len(values) * .95) - 1]}


def existing_notes(service, case):
    """Untimed reference. Give the existing note reader one verbatim sourced routine per turn."""
    from test_timeline import Brain

    from membrain import notes
    from membrain.helpers import Principal, uid

    brain = Brain(service, Principal(uid(), uid()))
    links = {}
    for i, turn in enumerate(case["turns"], 1):
        event = brain.say(turn["text"], conversation=f"day-{i}")
        note = notes.store_note(service, brain.principal, brain.brain, {
            "request_id": uid(), "text": turn["text"], "kind": "routine", "source_event_ids": [event]})
        if note["source_event_ids"] != [event]:
            raise RuntimeError("Missing note source")
        links[note["note_id"]] = event
    result = notes.list_notes(brain)
    rendered = notes.render_notes(result, budget=25_000) or ""
    if not result["complete"] or any(f"(id: {key})" not in rendered for key in links):
        raise RuntimeError("Incomplete notes reference")
    hints = []
    for item in result["items"]:
        line, = [line for line in rendered.splitlines() if f"(id: {item['event_id']})" in line]
        for state, label in NOTE_HINTS.items():
            if label in line:
                refs = (item.get("choice_evolution") or {}).get("sources") or item["statement_sources"]
                if len(refs) < 2 or any(links[r["note_id"]] != r["event_id"] for r in refs):
                    raise RuntimeError("Unverified note reference")
                hints.append(state)
    return "none" if not hints else hints[0] if len(hints) == 1 else "multiple"


def incomplete(service, case):
    """Untimed stress probe. Keep all cues and messages, but drop the last annotation."""
    turns = [*case["turns"][:-1], {**case["turns"][-1], "experience": None}]
    brain, originals, _ = seed(service, turns, "treatment")
    page = brain.timeline(event_ids=list(originals), experiences=True)
    visible = score(page, originals, case["expected"])["state"]
    remaining = dict(list(originals.items())[:-1])
    limited = brain.timeline(event_ids=list(remaining), experiences=True)
    return visible, score(limited, remaining, case["expected"])["state"]


def compare(service, cases):
    rows = []
    warm = {arm: [] for arm in ARMS}
    for index, case in enumerate(cases):
        row = {"case": index + 1, "expected": case["expected"], "messages": len(case["turns"])}
        order = ARMS if index % 2 == 0 else ARMS[::-1]
        pair = {arm: seed(service, case["turns"], arm) for arm in order}
        first = {}
        for repeat in range(WARM + 1):
            for arm in (order if repeat % 2 == 0 else order[::-1]):
                brain, originals, write_ms = pair[arm]
                page, ms = timed(brain.timeline, event_ids=list(originals), experiences=True)
                if repeat == 0:
                    first[arm] = page
                    row[arm] = {**score(page, originals, case["expected"]), "write_ms": write_ms,
                                "first_ms": ms}
                else:
                    if page != first[arm]:
                        raise RuntimeError(f"Unstable timeline for case {index + 1} in {arm}")
                    warm[arm].append(ms)
        rows.append(row)
    summary = {}
    for arm in ARMS:
        summary[arm] = {
            "correct": sum(row[arm]["correct"] for row in rows),
            "cases": len(rows),
            "verified_sources": sum(row[arm]["verified_sources"] for row in rows),
            "write_ms": stats([row[arm]["write_ms"] for row in rows]),
            "first_ms": stats([row[arm]["first_ms"] for row in rows]),
            "warm_ms": stats(warm[arm]),
        }
    for row, case in zip(rows, cases, strict=True):
        row["existing_notes"] = existing_notes(service, case)
        row["omit_last"], row["omit_and_miss_last"] = incomplete(service, case)
    for method in ("existing_notes", "omit_last", "omit_and_miss_last"):
        summary[method] = {"state_matches": sum(r[method] == r["expected"] for r in rows),
                           "unexpected_hints": sum(r[method] not in ("none", r["expected"]) for r in rows)}
    return {"summary": summary, "cases": rows}


def isolated(cases):
    os.environ.update(MEMBRAIN_SEMANTIC="0", PYTHON_DOTENV_DISABLED="1")
    sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
    from membrain import build_identity, desktop, embedded_database, local_profile
    from membrain.service import MemoryService
    from membrain.storage import Database

    package = ROOT / "src/membrain"
    if Path(build_identity.__file__).resolve().parent != package.resolve():
        raise RuntimeError("Imported a runtime from outside the checkout")
    with tempfile.TemporaryDirectory(prefix="mb-episodes-") as tmp:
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
                result = compare(MemoryService(database), cases)
        finally:
            embedded_database.stop(local_profile.load_profile(root))
    build = build_identity.manifest_digest(build_identity.package_manifest(package, ROOT))
    if build != build_identity.BUILD_ID:
        raise RuntimeError("Runtime changed during measurement")
    return {"build": build, "warm_reads_per_case": WARM, **result}


if __name__ == "__main__":
    source, output = map(Path, sys.argv[1:])
    if output.exists():
        raise FileExistsError(output)
    data = source.read_bytes()
    cases = json.loads(data)
    if not cases or len({case["id"] for case in cases}) != len(cases):
        raise ValueError("Expected nonempty cases with unique IDs")
    if any(case["expected"] not in STATES | {"none"} or not case["turns"] for case in cases):
        raise ValueError("Missing turns or invalid expected state")
    result = {"input_sha256": hashlib.sha256(data).hexdigest(), **isolated(cases)}
    with output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2)
    print(json.dumps(result["summary"]))
