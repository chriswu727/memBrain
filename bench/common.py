"""Shared pieces of bench step 1: the datasets, the 60 questions, the core memory and the distractor stream.

Everything here is deterministic given the two dataset files, ``authored_probes.json`` and the constants below, so
``build_manifest.py`` can freeze it and ``run_step1.py`` can rebuild it and refuse to run when a digest differs.

Reused from the existing model-free harnesses, unchanged:

- ``evaluations/longmemeval/evidence_recall.py``: the seeded question order (``sample``), how a history becomes
  stored turns (``turns_of``), the evidence predicate (``shown``) and the baseline's context (``raw_context``).
- ``evaluations/locomo/retrieval_recall.py``: the baseline ranking (``RawIndex``: BM25 and embedding ranks fused by
  reciprocal rank).
- ``evaluations/locomo/run_locomo.py``: LoCoMo sessions and turn text, starting an installation, waiting for
  embeddings.
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import subprocess
import sys
from pathlib import Path

BENCH = Path(__file__).resolve().parent
REPO = BENCH.parent
# Keep changes to the harness, tests and CI separate from the measured product. This is an exclusion list so
# new runtime inputs, the lockfile, migrations and the evaluation helpers imported below still count.
PRODUCT_PATHS = (".", ":(exclude)bench", ":(exclude)tests", ":(exclude).github/workflows")
sys.path.insert(0, str(REPO / "evaluations" / "longmemeval"))
sys.path.insert(0, str(REPO / "evaluations" / "locomo"))

from evidence_recall import sample, turns_of  # noqa: E402
from run_locomo import sessions as locomo_sessions  # noqa: E402
from run_locomo import turn_text  # noqa: E402

DATASETS = {
    "locomo10.json": "https://raw.githubusercontent.com/snap-research/locomo/main/data/locomo10.json",
    "longmemeval_s_cleaned.json":
        "https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/main/longmemeval_s_cleaned.json",
}
SIZES = (1_000, 10_000, 100_000)
DISTRACTOR_SEED = 20261210
RUNS = 3
LATENCY_QUERIES, WARMUPS, WRITE_SAMPLES = 200, 10, 50
WRITE_PROBE_POOL = 500  # 50 for each of 3 sizes x 3 runs, and 50 spare for a pilot.
WRITE_PROBE_CHARACTERS = (80, 400)
SKIP = 15  # Positions 0-14 of each LongMemEval type were used before (test sample and development set).
ASSISTANT_SET = REPO / "evaluations" / "longmemeval" / "results-2026-11-12" / "assistant-set-ids.txt"
KINDS = ("update", "time", "multi-session", "who-said-it")
LME_KINDS = {"update": "knowledge-update", "time": "temporal-reasoning", "multi-session": "multi-session",
             "who-said-it": "single-session-assistant"}
PER_KIND = 15
WHO_SAID_IT_FROM_DATASET = 8  # The other 7 are the authored probes.


def flat(text: str) -> str:
    return " ".join(text.split())


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def file_digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            hasher.update(block)
    return hasher.hexdigest()


def product_commit() -> str:
    """The most recent commit that changed the product relative to its first parent."""
    return subprocess.run(["git", "log", "-1", "--first-parent", "--format=%H", "--", *PRODUCT_PATHS],
                          cwd=REPO, check=True, capture_output=True, text=True).stdout.strip()


def load(data: Path) -> tuple[list[dict], list[dict]]:
    data = Path(data)
    return (json.loads((data / "longmemeval_s_cleaned.json").read_text(encoding="utf-8")),
            json.loads((data / "locomo10.json").read_text(encoding="utf-8")))


# Questions ----------------------------------------------------------------------------------------------------------

def authored() -> list[dict]:
    return json.loads((BENCH / "authored_probes.json").read_text(encoding="utf-8"))["probes"]


def authored_item(probe: dict) -> dict:
    """An authored probe in LongMemEval's shape, so that it is stored and scored by the same code."""
    position, sessions = 0, []
    for session in probe["sessions"]:
        turns = []
        for turn in session["turns"]:
            turns.append({"role": turn["role"], "content": turn["content"], "has_answer": position in probe["evidence"]})
            position += 1
        sessions.append(turns)
    names = [f"authored_{probe['id']}_{number}" for number in range(len(sessions))]
    return {"question_id": probe["id"], "question_type": "authored-who-said-it", "question": probe["question"],
            "answer": probe["answer"], "answer_session_ids": names, "haystack_session_ids": names,
            "haystack_dates": [session["date"] for session in probe["sessions"]], "haystack_sessions": sessions}


def select_questions(lme: list[dict]) -> list[dict]:
    """The 60 questions, in order. LongMemEval questions are taken in the existing harness's seeded order from
    position ``SKIP`` on (never used before), skipping one whose answer sessions an earlier choice already uses, so
    that no stored session belongs to two questions."""
    untouched = sample(lme, 10 ** 6, skip=SKIP)
    used_before = set(ASSISTANT_SET.read_text(encoding="utf-8").split())
    chosen, taken_sessions = [], set()
    for kind in KINDS:
        wanted = WHO_SAID_IT_FROM_DATASET if kind == "who-said-it" else PER_KIND
        count = 0
        for item in untouched:
            if count == wanted:
                break
            if item["question_type"] != LME_KINDS[kind] or taken_sessions & set(item["answer_session_ids"]):
                continue
            if kind == "who-said-it":
                roles = {turn["role"] for session in item["haystack_sessions"] for turn in session
                         if turn.get("has_answer")}
                if roles != {"assistant"} or item["question_id"] in used_before:
                    continue
            taken_sessions |= set(item["answer_session_ids"])
            chosen.append({"id": item["question_id"], "kind": kind, "source": "longmemeval", "authored": False,
                           "item": item})
            count += 1
        if count != wanted:
            raise SystemExit(f"Only {count} of {wanted} {kind} questions are available.")
    for probe in authored():
        chosen.append({"id": probe["id"], "kind": "who-said-it", "source": "authored", "authored": True,
                       "item": authored_item(probe), "suggested": probe["suggested"]})
    return chosen


def core_turns(question: dict) -> list[dict]:
    """The stored turns of one question: every turn of its answer sessions, as ``turns_of`` writes them."""
    return [turn for turn in turns_of(question["item"]) if turn["answer_session"]]


# Distractors --------------------------------------------------------------------------------------------------------

def _prefix(session_id: str) -> str:
    return re.sub(r"_\d+$", "", session_id.removeprefix("answer_"))


def distractor_units(lme: list[dict], locomo: list[dict], questions: list[dict]) -> list[tuple]:
    """Every session that may supply distractors, in the frozen seeded order.

    From LongMemEval: each haystack session once, except the evidence sessions of any question (``answer_*``) and any
    session that shares its identifier stem with an answer session of a chosen question. What is left is the filler
    the dataset itself uses as unrelated history. From LoCoMo: every session of the ten conversations; no benchmark
    question comes from LoCoMo.
    """
    related = {_prefix(name) for question in questions for name in question["item"]["answer_session_ids"]}
    units, seen = [], set()
    for item in lme:
        for name, date, session in zip(item["haystack_session_ids"], item["haystack_dates"],
                                       item["haystack_sessions"], strict=True):
            if name in seen:
                continue
            seen.add(name)
            if name.startswith("answer_") or _prefix(name) in related:
                continue
            units.append(("longmemeval", name, date, session))
    for conversation in locomo:
        for number, date, turns in locomo_sessions(conversation):
            units.append(("locomo", f"{conversation['sample_id']}-s{number}", date, turns))
    units.sort(key=lambda unit: (unit[0], unit[1]))
    random.Random(DISTRACTOR_SEED).shuffle(units)
    return units


def distractor_stream(units: list[tuple], taken: set[str]):
    """Messages of the units in order, each a real message, never one whose words were already taken.

    ``taken`` holds digests of the whitespace-normalised words of every message used so far (the core's too)."""
    for source, name, date, session in units:
        if source == "longmemeval":
            item = {"question_id": "d-" + name, "haystack_session_ids": [name], "haystack_dates": [date],
                    "haystack_sessions": [session], "answer_session_ids": []}
            for turn, original in zip(turns_of(item), session, strict=True):
                words = flat(original["content"])
                mark = digest(words)
                if not words or mark in taken:
                    continue
                taken.add(mark)
                yield {"source": source, "session": turn["session"], "role": turn["role"],
                       "turn_id": turn["exchange"], "text": turn["text"], "words": len(words)}
        else:
            for turn in session:
                words = flat(turn.get("text", ""))
                mark = digest(words)
                if not words or mark in taken:
                    continue
                taken.add(mark)
                yield {"source": source, "session": "dis-locomo-" + name, "role": "user", "turn_id": turn["dia_id"],
                       "text": turn_text(date, turn), "words": len(words)}


def build(lme: list[dict], locomo: list[dict]) -> dict:
    """The whole frozen plan: questions, core, distractors, write probes and latency queries."""
    questions = select_questions(lme)
    taken = set()
    for question in questions:
        item = question["item"]
        for name, session in zip(item["haystack_session_ids"], item["haystack_sessions"], strict=True):
            if name in item["answer_session_ids"]:
                taken.update(digest(flat(turn["content"])) for turn in session)
    units = distractor_units(lme, locomo, questions)
    low, high = WRITE_PROBE_CHARACTERS
    distractors, probes = [], []
    for message in distractor_stream(units, taken):
        if len(distractors) < SIZES[-1]:
            distractors.append(message)
        elif message["source"] == "longmemeval" and message["role"] == "user" and low <= message["words"] <= high:
            probes.append(message)
            if len(probes) == WRITE_PROBE_POOL:
                break
    if len(distractors) < SIZES[-1] or len(probes) < WRITE_PROBE_POOL:
        raise SystemExit("The datasets do not hold enough unrelated messages.")
    chosen = {question["id"] for question in questions}
    others = sorted((item for item in lme if item["question_id"] not in chosen), key=lambda item: item["question_id"])
    random.Random(DISTRACTOR_SEED + 1).shuffle(others)
    extra = LATENCY_QUERIES - len(questions)
    latency = ([(question["id"], question["item"]["question"]) for question in questions]
               + [(item["question_id"], item["question"]) for item in others[:extra]])
    random.Random(DISTRACTOR_SEED + 2).shuffle(latency)
    warmups = [(item["question_id"], item["question"]) for item in others[extra:extra + WARMUPS]]
    return {"questions": questions, "units": len(units), "distractors": distractors, "write_probes": probes,
            "latency": latency, "warmups": warmups}


def stream_digest(messages: list[dict]) -> str:
    """One digest for an ordered list of messages: their session, role, turn and text."""
    hasher = hashlib.sha256()
    for message in messages:
        hasher.update(digest("\x1f".join((message["session"], message["role"], message["turn_id"],
                                          message["text"]))).encode())
    return hasher.hexdigest()


def describe(messages: list[dict]) -> dict:
    sources, roles = {}, {}
    for message in messages:
        sources[message["source"]] = sources.get(message["source"], 0) + 1
        roles[message["role"]] = roles.get(message["role"], 0) + 1
    return {"messages": len(messages), "by_source": sources, "by_role": roles,
            "characters": sum(len(message["text"]) for message in messages),
            "sessions": len({message["session"] for message in messages}), "digest": stream_digest(messages)}


def core_messages(questions: list[dict]) -> list[dict]:
    """The core as a message stream, in question order."""
    return [{"source": question["source"], "session": turn["session"], "role": turn["role"],
             "turn_id": turn["exchange"], "text": turn["text"], "question": question["id"], "key": turn["key"]}
            for question in questions for turn in core_turns(question)]
