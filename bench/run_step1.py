"""Bench step 1: measure today's memBrain on the frozen benchmark at 1,000, 10,000 and 100,000 distractors.

    uv run python bench/run_step1.py --data DATA_DIR --out RUN_DIR        # everything; resumes where it stopped
    uv run python bench/run_step1.py --data DATA_DIR --out RUN_DIR --report

No model is called except memBrain's own embedding model, and no key is read (``*_API_KEY`` is removed from the
environment before the service starts). ``RUN_DIR`` must be outside the repository: it holds the installation, the
embedding model and the raw rows. What is measured, and how, is described in ``bench/README.md``.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import platform
import re
import shutil
import statistics
import subprocess
import time
from array import array
from collections import Counter
from pathlib import Path

for _name in [name for name in os.environ if name.endswith("_API_KEY")]:
    os.environ.pop(_name)  # Nothing here may reach a paid model, whatever the shell exported.

import common  # noqa: E402
from evidence_recall import RAW_EMBED_CHARACTERS, free_port, raw_context, shown  # noqa: E402
from retrieval_recall import WORD, RawIndex  # noqa: E402
from run_locomo import install_model, log, start, wait_for_embeddings  # noqa: E402

PRODUCER = "bench-step1"
FREE_BYTES = 2 * 1024 ** 3  # Stop before the run directory's disk has less than this left.
SEARCHABLE_TIMEOUT = 60.0
DATE_PREFIX = re.compile(r"^\(\d{4}/\d{2}/\d{2} \(\w+\) \d{2}:\d{2}\) ")
LINE = re.compile(r"^- \[([^\]]*)\] (.*)$")


class Stop(Exception):
    """A limit the brief sets was reached; what was measured so far is kept."""


# Environment --------------------------------------------------------------------------------------------------------

def _powershell(command: str) -> str:
    try:
        return subprocess.run(["powershell", "-NoProfile", "-Command", command], capture_output=True, encoding="oem",
                              errors="replace", timeout=60).stdout.strip()
    except Exception:
        return ""


def environment() -> dict:
    import numpy
    import onnxruntime

    def tool(*command):
        try:
            return subprocess.run(command, capture_output=True, encoding="oem", errors="replace", timeout=30).stdout.strip()
        except Exception:
            return ""

    return {
        "cpu": _powershell("(Get-CimInstance Win32_Processor).Name"),
        "cores": _powershell("(Get-CimInstance Win32_Processor).NumberOfCores"),
        "logical_processors": os.cpu_count(),
        "ram_gib": _powershell("[math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory/1GB,1)"),
        "gpu": _powershell("(Get-CimInstance Win32_VideoController).Name"),
        "os": _powershell("$o=Get-CimInstance Win32_OperatingSystem; $o.Caption + ' ' + $o.Version"),
        "disk": _powershell("(Get-CimInstance Win32_DiskDrive | ForEach-Object Model) -join '; '"),
        "platform": platform.platform(), "python": platform.python_version(), "uv": tool("uv", "--version"),
        "onnxruntime": onnxruntime.__version__, "onnxruntime_providers": onnxruntime.get_available_providers(),
        "numpy": numpy.__version__,
    }


# Frozen plan --------------------------------------------------------------------------------------------------------

def verified_plan(data: Path) -> tuple[dict, dict]:
    """The plan rebuilt from the datasets, refused unless it is the frozen one and the product is untouched."""
    frozen = json.loads((common.BENCH / "manifest.json").read_text(encoding="utf-8"))
    for name, entry in frozen["datasets"].items():
        if common.file_digest(Path(data) / name) != entry["sha256"]:
            raise SystemExit(f"{name} is not the file the manifest froze.")
    if common.file_digest(common.BENCH / "authored_probes.json") != frozen["authored_probes"]["sha256"]:
        raise SystemExit("authored_probes.json changed after the manifest was frozen.")
    if common.product_commit() != frozen["product_commit"]:
        raise SystemExit("The product commit is not the one the manifest froze.")
    dirty = subprocess.run(["git", "status", "--porcelain", "--", ".", ":(exclude)bench"], cwd=common.REPO,
                           capture_output=True, text=True).stdout
    dirty = [line for line in dirty.splitlines() if not line.startswith("??")]
    if dirty:
        raise SystemExit(f"Product files are modified: {dirty[:5]}")
    plan = common.build(*common.load(data))
    plan["core"] = common.core_messages(plan["questions"])
    checks = [(common.stream_digest(plan["core"]), frozen["core"]["digest"]),
              (common.stream_digest(plan["write_probes"]), frozen["write_probes"]["digest"]),
              ([name for name, _ in plan["latency"]], frozen["latency"]["queries"]),
              ([name for name, _ in plan["warmups"]], frozen["latency"]["warmups"]),
              ([question["id"] for question in plan["questions"]], [item["id"] for item in frozen["questions"]["items"]])]
    checks += [(common.stream_digest(plan["distractors"][:int(size)]), entry["digest"])
               for size, entry in frozen["distractors"]["sizes"].items()]
    if any(built != kept for built, kept in checks):
        raise SystemExit("The rebuilt plan differs from bench/manifest.json.")
    return plan, frozen


# The installation ---------------------------------------------------------------------------------------------------

def open_brain(directory: Path, cache: Path) -> None:
    from membrain import host
    from membrain.embedded_database import default_engine
    from membrain.local_profile import ensure_profile

    directory.mkdir(parents=True, exist_ok=True)
    if not (directory / "profile.json").exists():
        ensure_profile(directory, api_port=free_port(), database_port=free_port(), database_engine=default_engine())
    host.ensure_installation(directory)
    install_model(directory, cache)
    start(directory)


def restart(directory: Path) -> None:
    from membrain import desktop

    try:
        desktop.stop(directory)
    except desktop.DesktopError:
        pass
    start(directory)


def status(directory: Path) -> dict:
    """Counts from the service: recorded messages, embedding jobs still pending, failed jobs."""
    from membrain import host

    with host.ready_client(directory) as client:
        return client.memory_status()


def store(directory: Path, messages: list[dict], progress: Path, deadline: float | None) -> dict:
    """Deliver messages as the hooks would, in order; resumable, and idempotent per message."""
    from membrain import host

    done = int(progress.read_text()) if progress.exists() else 0
    host.resume(directory)
    started, refused = time.monotonic(), 0
    with host.ready_client(directory) as client:
        for position in range(done, len(messages)):
            message = messages[position]
            record = host.message_record(message["session"], message["role"], message["text"],
                                         turn_id=message["turn_id"], producer=PRODUCER)
            refused += not host.deliver(directory, client, record)
            if position % 500 == 499 or position == len(messages) - 1:
                progress.write_text(str(position + 1))
                if position % 5000 == 4999:
                    log("stored", position + 1, "of", len(messages), round(time.monotonic() - started), "s")
                if shutil.disk_usage(directory).free < FREE_BYTES:
                    raise Stop("less than 2 GiB free on the run directory's disk")
                if deadline is not None and time.monotonic() > deadline:
                    raise Stop("ingestion passed the time limit while storing")
    host.pause(directory)  # Questions must never become memories.
    return {"delivered": len(messages) - done, "refused": refused, "store_seconds": round(time.monotonic() - started, 1)}


def spooled(directory: Path) -> int:
    """Bytes waiting in the host-side queue: not zero means the service did not take every message."""
    from membrain import host

    return sum(path.stat().st_size for path in host.state_directory(directory).glob("spool.jsonl") if path.is_file())


def directory_bytes(path: Path) -> int:
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


# Baseline -----------------------------------------------------------------------------------------------------------

class Baseline(RawIndex):
    """``RawIndex`` over a prefix of the stored messages, with the embeddings computed once and kept on disk.

    The ranking is ``RawIndex``'s: the same BM25 terms, the same cosine scores, the same reciprocal-rank fusion and
    the same tie-breaks. Only the arithmetic is vectorised so that 100,000 messages can be ranked; ``self_check``
    compares the two on the same data before anything is measured.
    """

    def __init__(self, texts: list[str], vectors, provider):
        import numpy

        self.ids = list(range(len(texts)))
        self.texts = texts
        self.provider = provider
        self.vectors = vectors
        self.lengths = numpy.zeros(len(texts))
        self.frequency = Counter()
        postings: dict[str, tuple[array, array]] = {}
        for index, text in enumerate(texts):
            tokens = WORD.findall(text.lower())
            self.lengths[index] = len(tokens)
            for word, count in Counter(tokens).items():
                documents, counts = postings.setdefault(word, (array("I"), array("I")))
                documents.append(index)
                counts.append(count)
                self.frequency[word] += 1
        self.postings = {word: (numpy.frombuffer(documents, dtype=numpy.uint32).astype(numpy.int64),
                                numpy.frombuffer(counts, dtype=numpy.uint32).astype(numpy.float64))
                         for word, (documents, counts) in postings.items()}
        self.average = float(self.lengths.sum()) / max(1, len(texts))
        self.order = numpy.arange(len(texts))

    def _bm25(self, query: str):
        import numpy

        total, scores = len(self.ids), numpy.zeros(len(self.ids))
        for word in WORD.findall(query.lower()):
            if word not in self.postings:
                continue
            documents, counts = self.postings[word]
            idf = math.log(1 + (total - self.frequency[word] + 0.5) / (self.frequency[word] + 0.5))
            scores[documents] += idf * counts * 2.2 / (
                counts + 1.2 * (0.25 + 0.75 * self.lengths[documents] / self.average))
        return numpy.lexsort((self.order, -scores))

    def rank(self, query: str) -> list[int]:
        import numpy

        lexical = self._bm25(query)
        scores = (self.vectors @ self._embed([query], "query")[0]).astype(numpy.float64)
        semantic = numpy.lexsort((self.order, -scores))
        fused = numpy.zeros(len(self.ids))
        for order in (lexical, semantic):
            fused[order] += 1.0 / (60 + self.order)
        return numpy.lexsort((self.order, -fused)).tolist()


def self_check(texts: list[str], vectors, provider, queries: list[str]) -> None:
    """``Baseline`` must rank exactly as ``RawIndex`` does on the same texts and vectors."""
    reference = RawIndex.__new__(RawIndex)
    reference.ids, reference.texts = list(range(len(texts))), texts
    reference.tokens = [WORD.findall(text.lower()) for text in texts]
    reference.frequency = Counter(word for tokens in reference.tokens for word in set(tokens))
    reference.average = sum(map(len, reference.tokens)) / max(1, len(reference.tokens))
    reference.provider, reference.vectors = provider, vectors
    mine = Baseline(texts, vectors, provider)
    for query in queries:
        if reference.rank(query) != mine.rank(query):
            raise SystemExit("The vectorised baseline does not rank as RawIndex does.")


def baseline_vectors(out: Path, texts: list[str], provider):
    """Unit document vectors for ``texts``, computed once (longest first, 32 at a time) and kept in ``out``."""
    import numpy

    path, mark = out / "vectors.npy", out / "vectors.rows"
    out.mkdir(parents=True, exist_ok=True)
    vectors = numpy.load(path) if path.exists() else numpy.zeros((0, 384), dtype="float32")
    have = int(mark.read_text()) if mark.exists() else 0
    vectors = vectors[:have]
    if have < len(texts):
        todo = sorted(range(have, len(texts)), key=lambda index: -len(texts[index]))
        fresh = numpy.zeros((len(texts) - have, 384), dtype="float32")
        started = time.monotonic()
        for start_at in range(0, len(todo), 32):
            batch = todo[start_at:start_at + 32]
            result = provider.embed([texts[index] for index in batch], timeout_seconds=600.0, purpose="document")
            for index, vector in zip(batch, result.vectors, strict=True):
                fresh[index - have] = vector
            if start_at % 6400 == 0:
                log("baseline embedded", start_at, "of", len(todo), round(time.monotonic() - started), "s")
        fresh /= numpy.maximum(numpy.linalg.norm(fresh, axis=1, keepdims=True), 1e-9)
        vectors = numpy.concatenate([vectors, fresh])
        numpy.save(path, vectors)
        mark.write_text(str(len(texts)))
    return vectors[:len(texts)]


# Scoring ------------------------------------------------------------------------------------------------------------

def split_lines(context: str) -> tuple[list[tuple[str, str]], str]:
    """(label, text) of every line said by someone other than the assistant, and the context without the lines
    labelled as the assistant's. History lines carry no speaker: they are the user's own messages."""
    others, kept = [], []
    for line in context.splitlines():
        match = LINE.match(line)
        label = match.group(1).split(" · ", 1)[1] if match and " · " in match.group(1) else None
        if label is not None and label.startswith("assistant said"):
            continue
        kept.append(line)
        if match:
            others.append((label or "history", match.group(2)))
    return others, common.flat("\n".join(kept))


def assistant_pieces(question: dict) -> list[str]:
    """50-character pieces of the assistant's turns in this question's sessions that no user turn there contains."""
    turns = common.core_turns(question)
    user = " \x00 ".join(common.flat(turn["text"]) for turn in turns if turn["role"] == "user")
    found = []
    for turn in turns:
        if turn["role"] != "assistant":
            continue
        words = common.flat(DATE_PREFIX.sub("", turn["text"]))
        for offset in range(0, max(1, len(words) - 49), 25):
            piece = words[offset:offset + 50]
            if len(piece) >= 30 and piece not in user:
                found.append(piece)
    return found


def misattributed(context: str, question: dict, pieces: list[str]) -> dict:
    """Assistant words of this question's sessions that the context shows without the assistant's label."""
    _, rest = split_lines(context)
    lowered = rest.lower()
    phrases = [phrase for phrase in question.get("suggested", []) if phrase.lower() in lowered]
    return {"pieces": sum(piece in rest for piece in pieces), "suggested_as_user": phrases,
            "suggested_shown": [phrase for phrase in question.get("suggested", [])
                                if phrase.lower() in common.flat(context).lower()]}


class Corpus:
    """Who wrote a line, by its words: used to find any stored assistant message shown under another label."""

    def __init__(self, messages: list[dict]):
        self.blobs = {role: " \x00 ".join(common.flat(message["text"]) for message in messages
                                          if message["role"] == role) for role in ("user", "assistant")}
        self.known: dict[str, str] = {}

    def author(self, text: str) -> str:
        text = text.strip("… ")
        middle = text[max(0, len(text) // 2 - 20):len(text) // 2 + 20]
        if len(middle) < 20:
            return "short"
        if middle not in self.known:
            in_user, in_assistant = middle in self.blobs["user"], middle in self.blobs["assistant"]
            self.known[middle] = ("both" if in_user and in_assistant else "user" if in_user else
                                  "assistant" if in_assistant else "unknown")
        return self.known[middle]

    def wrong_labels(self, context: str) -> list[str]:
        others, _ = split_lines(context)
        return [f"[{label}] {text[:120]}" for label, text in others if self.author(text) == "assistant"]


# Passes -------------------------------------------------------------------------------------------------------------

def append(path: Path, row: dict) -> None:
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")


def rows_of(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def warm_up(directory: Path, plan: dict, index: Baseline, tag: str) -> None:
    from membrain import host

    with host.ready_client(directory) as client:
        for number, (_, text) in enumerate(plan["warmups"]):
            session = f"warm-{tag}-{number}"
            host.session_context(directory, session)
            host.prompt_context(directory, session, text)
            host.recall(client, text)
            index.rank(text)


def evidence_pass(directory: Path, plan: dict, index: Baseline, stored: list[dict], corpus: Corpus, path: Path,
                  contexts: Path, tag: str) -> None:
    from membrain import host

    done = {row["id"] for row in rows_of(path)}
    contexts.mkdir(parents=True, exist_ok=True)
    for question in plan["questions"]:
        if question["id"] in done:
            continue
        text = question["item"]["question"]
        session = f"q-{tag}-{question['id']}"
        first = time.perf_counter()
        opening = host.session_context(directory, session)
        second = time.perf_counter()
        recalled = host.prompt_context(directory, session, text) or ""
        third = time.perf_counter()
        with host.ready_client(directory) as client:
            tool = host.recall_context(client, text, current_conversation=session, replies=True) or ""
        context = opening + "\n\n" + recalled
        order = index.rank(text)
        fixed = type("Ranked", (), {"rank": staticmethod(lambda query: order)})
        baseline = "\n".join(raw_context(fixed, stored, text, len(context)))
        block = "\n".join(raw_context(fixed, stored, text, len(recalled)))
        turns = common.core_turns(question)
        evidence = [turn for turn in turns if turn["evidence"]]
        pieces = assistant_pieces(question)
        row = {"id": question["id"], "kind": question["kind"], "authored": question["authored"],
               "evidence": [turn["key"] for turn in evidence], "evidence_roles": [turn["role"] for turn in evidence]}
        for arm, shown_in in (("M", context), ("M_block", recalled), ("T", tool), ("R", baseline), ("R_block", block)):
            row[arm] = [turn["key"] for turn in evidence if shown(shown_in, turn)]
        row["M_or_T"] = [turn["key"] for turn in evidence if shown(recalled, turn) or shown(tool, turn)]
        row["who_M"] = misattributed(context, question, pieces)
        row["who_T"] = misattributed(tool, question, pieces)
        row["wrong_labels_M"] = corpus.wrong_labels(context)
        row["wrong_labels_T"] = corpus.wrong_labels(tool)
        row.update({"characters": len(context), "recall_characters": len(recalled), "tool_characters": len(tool),
                    "raw_characters": len(baseline), "raw_block_characters": len(block),
                    "session_ms": round((second - first) * 1000, 1), "prompt_ms": round((third - second) * 1000, 1)})
        (contexts / f"{question['id']}.txt").write_text(
            "\n\n".join((f"QUESTION: {text}", "=== SESSION CONTEXT ===", opening, "=== PROMPT CONTEXT ===", recalled,
                         "=== RECALL TOOL, REPLIES INCLUDED ===", tool, "=== BASELINE, BLOCK SIZE ===", block)),
            encoding="utf-8")
        append(path, row)


def latency_pass(directory: Path, plan: dict, index: Baseline, path: Path, tag: str) -> None:
    from membrain import host

    done = len(rows_of(path))
    with host.ready_client(directory) as client:
        for number, (name, text) in enumerate(plan["latency"]):
            if number < done:
                continue
            session = f"lat-{tag}-{number}"
            first = time.perf_counter()
            host.session_context(directory, session)
            second = time.perf_counter()
            recalled = host.prompt_context(directory, session, text) or ""
            third = time.perf_counter()
            response = host.recall(client, text)
            fourth = time.perf_counter()
            index.rank(text)
            fifth = time.perf_counter()
            append(path, {"n": number, "id": name, "session_ms": round((second - first) * 1000, 2),
                          "prompt_ms": round((third - second) * 1000, 2),
                          "recall_ms": round((fourth - third) * 1000, 2),
                          "baseline_ms": round((fifth - fourth) * 1000, 2), "recall_characters": len(recalled),
                          "items": len((response.get("result") or {}).get("items", []))})


def write_pass(directory: Path, probes: list[dict], path: Path, tag: str) -> None:
    """Store one real message, then ask recall for it until it is shown; then wait until nothing is left to index."""
    from membrain import host

    done = len(rows_of(path))
    host.resume(directory)
    try:
        with host.ready_client(directory) as client:
            for number, probe in enumerate(probes):
                if number < done:
                    continue
                query = DATE_PREFIX.sub("", probe["text"])
                record = host.message_record(f"write-{tag}", "user", probe["text"], turn_id=f"w{number}",
                                             producer=PRODUCER)
                started = time.perf_counter()
                accepted = host.deliver(directory, client, record)
                delivered = time.perf_counter()
                found, polls = None, 0
                while found is None and time.perf_counter() - started < SEARCHABLE_TIMEOUT:
                    polls += 1
                    context = host.recall_context(client, query, current_conversation=f"write-check-{tag}") or ""
                    if shown(context, probe):
                        found = time.perf_counter()
                indexed, patience = None, time.perf_counter() + SEARCHABLE_TIMEOUT
                while indexed is None and time.perf_counter() < patience:
                    state = client.memory_status()
                    if state.get("pending_jobs") == 0 and state.get("index_lag", 0) == 0:
                        indexed = time.perf_counter()
                    else:
                        time.sleep(0.02)
                append(path, {"n": number, "accepted": bool(accepted), "characters": len(probe["text"]),
                              "deliver_ms": round((delivered - started) * 1000, 2), "polls": polls,
                              "searchable_ms": None if found is None else round((found - started) * 1000, 2),
                              "indexed_ms": None if indexed is None else round((indexed - started) * 1000, 2)})
    finally:
        host.pause(directory)


# Orchestration ------------------------------------------------------------------------------------------------------

def run(args) -> None:
    from membrain import desktop
    from membrain.local_embeddings import LocalEmbeddingProvider, download, installed

    out = Path(args.out).resolve()
    if common.REPO in out.parents or out == common.REPO:
        raise SystemExit("--out must be outside the repository.")
    plan, frozen = verified_plan(Path(args.data))
    sizes = [int(value) for value in args.sizes.split(",")]
    rows, cache, directory = out / "rows", out / "model-cache", out / "brain"
    rows.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    (rows / "environment.json").write_text(json.dumps(environment(), indent=2, ensure_ascii=False), encoding="utf-8")
    if not installed(cache):
        download(cache)
    provider = LocalEmbeddingProvider(installed(cache), threads=args.baseline_threads)
    everything = plan["core"] + plan["distractors"][:max(sizes)]
    cut = [message["text"][:RAW_EMBED_CHARACTERS] for message in everything]
    # A pilot checks the harness on one run and writes only the 50 spare probes, never those of the real runs.
    runs = 1 if args.pilot else common.RUNS
    probes = plan["write_probes"][-common.WRITE_SAMPLES:] * 9 if args.pilot else plan["write_probes"]
    core = len(plan["core"])
    size = previous = 0
    try:
        open_brain(directory, cache)
        if not (rows / "ingest-core.json").exists():
            summary = store(directory, plan["core"], out / "progress-core.txt", None)
            waited = time.monotonic()
            wait_for_embeddings(directory, timeout=4 * 3600)
            summary.update({"embed_seconds": round(time.monotonic() - waited, 1), "status": status(directory),
                            "spooled_bytes": spooled(directory)})
            (rows / "ingest-core.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
            log("core", summary)
        for position, size in enumerate(sizes):
            tag_ingest = rows / f"ingest-{size}.json"
            if not tag_ingest.exists():
                deadline = time.monotonic() + args.ingest_limit_hours * 3600
                try:
                    summary = store(directory, plan["distractors"][previous:size], out / f"progress-{size}.txt",
                                    deadline)
                except Stop as stop:
                    raise Stop(f"ingesting {size}: {stop}") from stop
                # A call that resumes a size stopped while indexing keeps the first call's storing figures, and
                # indexing time is wall-clock time since storing ended, whatever ran or paused in between.
                kept = out / f"stored-{size}.json"
                if kept.exists():
                    summary = {**json.loads(kept.read_text(encoding="utf-8")), "resumed_after_time_limit": True}
                else:
                    summary["stored_at"] = time.time()
                    summary["status_after_storing"] = status(directory)
                    kept.write_text(json.dumps(summary), encoding="utf-8")
                try:
                    wait_for_embeddings(directory, timeout=max(60.0, deadline - time.monotonic()))
                except RuntimeError as error:
                    raise Stop(f"ingesting {size} passed the time limit while indexing") from error
                summary.update({"embed_seconds": round(time.time() - summary.pop("stored_at"), 1),
                                "status": status(directory),
                                "spooled_bytes": spooled(directory), "installation_bytes": directory_bytes(directory),
                                "expected_messages": core + size + position * common.RUNS * common.WRITE_SAMPLES})
                tag_ingest.write_text(json.dumps(summary, indent=2), encoding="utf-8")
                log("ingested", size, summary)
            previous = size
            stored = everything[:core + size]
            if args.ingest_only:
                continue
            vectors = baseline_vectors(out / "baseline", cut[:core + size], provider)
            if position == 0:
                self_check(cut[:core], vectors[:core], provider, [text for _, text in plan["latency"][:5]])
            index = Baseline(cut[:core + size], vectors, provider)
            corpus = Corpus(stored)
            for number in range(1, runs + 1):
                tag = f"{size}-r{number}"
                finished = rows / f"done-{tag}"
                if finished.exists():
                    continue
                restart(directory)
                warm_up(directory, plan, index, tag)
                evidence_pass(directory, plan, index, stored, corpus, rows / f"evidence-{tag}.jsonl",
                              out / "contexts" / tag, tag)
                latency_pass(directory, plan, index, rows / f"latency-{tag}.jsonl", tag)
                finished.write_text(json.dumps(status(directory)), encoding="utf-8")
                log("measured", tag)
            for number in range(1, runs + 1):
                tag = f"{size}-r{number}"
                finished = rows / f"written-{tag}"
                if finished.exists():
                    continue
                restart(directory)
                warm_up(directory, plan, index, "w" + tag)
                first = (position * common.RUNS + number - 1) * common.WRITE_SAMPLES
                write_pass(directory, probes[first:first + common.WRITE_SAMPLES], rows / f"write-{tag}.jsonl", tag)
                wait_for_embeddings(directory, timeout=3600)
                finished.write_text(json.dumps(status(directory)), encoding="utf-8")
                log("write measured", tag)
    except Stop as stop:
        from membrain import host

        host.pause(directory)
        detail = {"reason": str(stop), "at": time.strftime("%Y-%m-%d %H:%M:%S"),
                  "limit_hours": args.ingest_limit_hours, "status": status(directory),
                  "stored": {path.stem: int(path.read_text()) for path in out.glob("progress-*.txt")},
                  "installation_bytes": directory_bytes(directory)}
        (rows / f"stopped-{size}-{time.strftime('%Y%m%d-%H%M%S')}.json").write_text(json.dumps(detail, indent=2),
                                                                                  encoding="utf-8")
        log("STOPPED:", detail)
        progress = out / f"progress-{size}.txt"
        have = previous + (int(progress.read_text()) if progress.exists() else 0)
        if not args.pilot and not args.ingest_only and have > previous:
            # What recall does on the store as it stands, indexing still running: one pass, reported apart.
            tag = f"{have}-partial"
            vectors = baseline_vectors(out / "baseline", cut[:core + have], provider)
            index = Baseline(cut[:core + have], vectors, provider)
            restart(directory)
            warm_up(directory, plan, index, tag)
            before = status(directory)
            evidence_pass(directory, plan, index, everything[:core + have], Corpus(everything[:core + have]),
                          rows / f"evidence-{tag}.jsonl", out / "contexts" / tag, tag)
            middle = status(directory)
            latency_pass(directory, plan, index, rows / f"latency-{tag}.jsonl", tag)
            (rows / f"partial-{tag}.json").write_text(json.dumps(
                {"tag": tag, "distractors_stored": have, "target_size": size, "status_before": before,
                 "status_after_evidence": middle, "status_after_latency": status(directory)}, indent=2),
                encoding="utf-8")
            log("partial measured", tag)
    finally:
        try:
            desktop.stop(directory)
        except desktop.DesktopError:
            pass


# Report -------------------------------------------------------------------------------------------------------------

def percentile(values: list[float], share: float) -> float:
    """Nearest rank: the ``ceil(share * n)``-th sorted observation (of 200, p95 is the 190th)."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def spread(values: list[float]) -> dict:
    return {"mean": round(statistics.fmean(values), 4), "min": round(min(values), 4), "max": round(max(values), 4)}


def measured(rows: Path, tags: list[str]) -> dict:
    """Recall, who-said-it counts, context sizes and latency over the runs named by ``tags``."""
    groups = [(kind, lambda row, kind=kind: row["kind"] == kind) for kind in common.KINDS]
    groups += [("who-said-it (dataset)", lambda row: row["kind"] == "who-said-it" and not row["authored"]),
               ("who-said-it (authored)", lambda row: row["kind"] == "who-said-it" and row["authored"]),
               ("all", lambda row: True)]
    evidence = {tag: rows_of(rows / f"evidence-{tag}.jsonl") for tag in tags}
    block = {"runs": tags, "recall": {}, "who_said_it": {}, "latency": {}}
    if not tags:
        return block
    for name, keep in groups:
        entry = {"questions": sum(keep(row) for row in evidence[tags[0]])}
        for arm in ("M_block", "R_block", "M", "R", "T", "M_or_T"):
            complete, share = [], []
            for tag in tags:
                items = [row for row in evidence[tag] if keep(row)]
                complete.append(sum(len(row[arm]) == len(row["evidence"]) for row in items) / len(items))
                share.append(statistics.fmean(len(row[arm]) / len(row["evidence"]) for row in items))
            entry[arm] = {"all_evidence": spread(complete), "evidence_share": spread(share)}
        block["recall"][name] = entry
    for name, keep in groups[3:]:
        block["who_said_it"][name] = {}
        for arm in ("M", "T"):
            per_run = []
            for tag in tags:
                items = [row for row in evidence[tag] if keep(row)]
                per_run.append({
                    "questions_with_assistant_words_unlabelled": sum(
                        bool(row[f"who_{arm}"]["pieces"] or row[f"who_{arm}"]["suggested_as_user"]) for row in items),
                    "suggestion_shown_as_user": sum(bool(row[f"who_{arm}"]["suggested_as_user"]) for row in items),
                    "suggestion_shown_at_all": sum(bool(row[f"who_{arm}"]["suggested_shown"]) for row in items),
                    "stored_assistant_lines_under_another_label": sum(len(row[f"wrong_labels_{arm}"]) for row in items)})
            block["who_said_it"][name][arm] = per_run
    block["context_characters"] = spread([statistics.fmean(row["characters"] for row in evidence[tag]) for tag in tags])
    block["recall_block_characters"] = spread([statistics.fmean(row["recall_characters"] for row in evidence[tag])
                                               for tag in tags])
    for field in ("prompt_ms", "recall_ms", "session_ms", "baseline_ms"):
        per_run = [[row[field] for row in rows_of(rows / f"latency-{tag}.jsonl")] for tag in tags]
        per_run = [values for values in per_run if len(values) == common.LATENCY_QUERIES]
        if per_run:
            block["latency"][field] = {"p50": spread([percentile(values, .5) for values in per_run]),
                                       "p95": spread([percentile(values, .95) for values in per_run]),
                                       "max": spread([max(values) for values in per_run]), "runs": len(per_run)}
    return block


def summarize(rows: Path) -> dict:
    sizes = sorted(int(path.stem.split("-")[1]) for path in rows.glob("ingest-*.json") if path.stem != "ingest-core")
    summary = {"environment": json.loads((rows / "environment.json").read_text(encoding="utf-8")),
               "core": json.loads((rows / "ingest-core.json").read_text(encoding="utf-8")), "sizes": {}}
    summary["stored"] = {path.stem.removeprefix("stored-"): json.loads(path.read_text(encoding="utf-8"))
                         for path in sorted(rows.parent.glob("stored-*.json"))}
    summary["stopped"] = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(rows.glob("stopped-*.json"))]
    for size in sizes:
        block = {"ingest": json.loads((rows / f"ingest-{size}.json").read_text(encoding="utf-8"))}
        block.update(measured(rows, [f"{size}-r{number}" for number in range(1, common.RUNS + 1)
                                     if (rows / f"done-{size}-r{number}").exists()]))
        written = [rows_of(rows / f"write-{size}-r{number}.jsonl") for number in range(1, common.RUNS + 1)
                   if (rows / f"written-{size}-r{number}").exists()]
        writes = {"runs": len(written)}
        for field in ("searchable_ms", "indexed_ms", "deliver_ms"):
            # A message never shown (or never indexed) within the timeout counts as the timeout, not as absent.
            usable = [[SEARCHABLE_TIMEOUT * 1000 if row[field] is None else row[field] for row in items]
                      for items in written]
            if written and all(usable):
                writes[field] = {"p50": spread([percentile(values, .5) for values in usable]),
                                 "p95": spread([percentile(values, .95) for values in usable]),
                                 "max": spread([max(values) for values in usable])}
            writes[field + "_missing"] = sum(row[field] is None for items in written for row in items)
        writes["refused"] = sum(not row["accepted"] for items in written for row in items)
        block["write"] = writes
        summary["sizes"][str(size)] = block
    # A size whose indexing did not finish in time: measured once as it stood, never mixed with the clean sizes.
    summary["partial"] = {}
    for path in sorted(rows.glob("partial-*.json")):
        state = json.loads(path.read_text(encoding="utf-8"))
        summary["partial"][path.stem.removeprefix("partial-")] = {**state, **measured(rows, [state["tag"]])}
    return summary


def report(args) -> None:
    rows = Path(args.out).resolve() / "rows"
    summary = summarize(rows)
    target = Path(args.results).resolve() if args.results else common.BENCH / "results-step1"
    target.mkdir(parents=True, exist_ok=True)
    for stale in target.glob("*.json*"):  # Only what an earlier report copied here.
        stale.unlink()
    for path in sorted([*rows.glob("*.json*"), *rows.parent.glob("stored-*.json")]):
        shutil.copyfile(path, target / path.name)
    (target / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8",
                                         newline="\n")

    def cell(entry, scale=100, unit="%", digits=1):
        return (f"{entry['mean'] * scale:.{digits}f}{unit} ({entry['min'] * scale:.{digits}f}-"
                f"{entry['max'] * scale:.{digits}f})")

    lines = ["| Kind | n | " + " | ".join(f"memBrain {int(size):,} | baseline {int(size):,}" for size in summary["sizes"])
             + " |", "| --- | ---: |" + " ---: | ---: |" * len(summary["sizes"])]
    names = [*common.KINDS[:3], "who-said-it", "who-said-it (dataset)", "who-said-it (authored)", "all"]
    for name in names:
        cells = []
        for block in summary["sizes"].values():
            entry = block["recall"].get(name) or {}
            cells += [cell(entry[arm]["all_evidence"]) if arm in entry else "-" for arm in ("M_block", "R_block")]
        count = next((block["recall"][name]["questions"] for block in summary["sizes"].values() if block["recall"].get(name)), "")
        lines.append(f"| {name} | {count} | " + " | ".join(cells) + " |")
    lines += ["", "| Size | hook p50 ms | hook p95 ms | recall p50 ms | recall p95 ms | baseline p50 / p95 ms | "
              "searchable p50 ms | searchable p95 ms | indexed p95 ms |", "| ---: |" + " ---: |" * 8]
    for size, block in summary["sizes"].items():
        latency, write = block["latency"], block["write"]

        def time_cell(group, field, key):
            return cell(group[field][key], 1, "", 0) if field in group else "-"

        lines.append(f"| {int(size):,} | {time_cell(latency, 'prompt_ms', 'p50')} | {time_cell(latency, 'prompt_ms', 'p95')} | "
                     f"{time_cell(latency, 'recall_ms', 'p50')} | {time_cell(latency, 'recall_ms', 'p95')} | "
                     f"{time_cell(latency, 'baseline_ms', 'p50')} / {time_cell(latency, 'baseline_ms', 'p95')} | "
                     f"{time_cell(write, 'searchable_ms', 'p50')} | {time_cell(write, 'searchable_ms', 'p95')} | "
                     f"{time_cell(write, 'indexed_ms', 'p95')} |")
    for name, block in summary["partial"].items():
        latency = block["latency"]
        pending = block["status_before"]["embedding_pending"], block["status_after_latency"]["embedding_pending"]
        lines += ["", f"Not clean: {block['distractors_stored']:,} distractors stored, indexing unfinished "
                      f"({pending[0]:,} embedding jobs pending before the pass, {pending[1]:,} after); one pass.", ""]
        lines += [f"- {kind}: memBrain {block['recall'][kind]['M_block']['all_evidence']['mean']:.1%}, baseline "
                  f"{block['recall'][kind]['R_block']['all_evidence']['mean']:.1%}" for kind in names]
        lines += [f"- {field}: p50 {latency[field]['p50']['mean']:.0f} ms, p95 {latency[field]['p95']['mean']:.0f} ms"
                  for field in ("prompt_ms", "recall_ms", "baseline_ms") if field in latency]
    (target / "tables.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print("\n".join(lines))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--data", help="Directory holding locomo10.json and longmemeval_s_cleaned.json")
    parser.add_argument("--out", required=True, help="Run directory, outside the repository")
    parser.add_argument("--sizes", default=",".join(map(str, common.SIZES)))
    parser.add_argument("--ingest-limit-hours", type=float, default=4.0,
                        help="Stop when storing and indexing one size takes longer than this")
    parser.add_argument("--baseline-threads", type=int, default=8)
    parser.add_argument("--ingest-only", action="store_true", help="Store and index the sizes, measure nothing")
    parser.add_argument("--pilot", action="store_true",
                        help="Check the harness: one run per size, and only the 50 spare write probes")
    parser.add_argument("--report", action="store_true", help="Only summarize the rows already measured")
    parser.add_argument("--results", default="", help="Where the report goes; default bench/results-step1")
    args = parser.parse_args()
    if not args.report:
        if not args.data:
            parser.error("--data is required to run")
        run(args)
    if not args.pilot and not args.ingest_only:
        report(args)


if __name__ == "__main__":
    main()
