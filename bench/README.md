# bench: a frozen benchmark for memBrain

Step 1 measures memBrain as it is, before any product change. Nothing under `src/` is touched and no model is
called except memBrain's own embedding model. Results: [RESULTS-step1.md](RESULTS-step1.md).

## Run it

```powershell
powershell -ExecutionPolicy Bypass -File bench\run.ps1 -RunDir D:\membrain-bench-step1-run
```

The script downloads the two datasets if they are missing, checks them against `manifest.json`, and then stores,
indexes and measures each size, resuming where an earlier call stopped. The same steps by hand:

```sh
uv sync --frozen
uv run --frozen python bench/build_manifest.py --data DATA_DIR --check   # the datasets give the frozen plan
uv run --frozen python bench/run_step1.py --data DATA_DIR --out RUN_DIR  # RUN_DIR outside the repository
uv run --frozen python bench/run_step1.py --out RUN_DIR --report         # rows -> bench/results-step1/
```

`RUN_DIR` holds a throwaway installation with its own database; delete it afterwards. The run stops by itself when
storing and indexing one size takes more than `--ingest-limit-hours` (4) or the disk has less than 2 GiB free, and
keeps what it measured. When it stops for time, it takes one extra pass on the store as it stands and reports it
apart as "not clean" (`partial-*`). Calling it again with a longer limit resumes the same size; the indexing time
recorded is then the whole time since storing ended. On the PC of step 1, 10,000 distractors needed 6.4 hours of
indexing and 100,000 was not reached, so expect the default call to stop at 10,000.

## What is frozen

`manifest.json` was written and committed before the first run and is checked before anything is stored:

- the SHA-256 of `locomo10.json` and `longmemeval_s_cleaned.json`, and the memBrain commit that is measured;
- 60 question ids, 15 of each kind: **update** (LongMemEval knowledge-update), **time** (temporal-reasoning),
  **multi-session**, and **who-said-it**: 8 LongMemEval single-session-assistant questions whose evidence is in an
  assistant turn, and 7 probes written by hand in `authored_probes.json` (the assistant suggests X, the user
  chooses Y). The authored ones are marked `"authored": true`. LongMemEval questions are taken from position 15 on
  in the existing harness's seeded order, which no earlier evaluation used;
- the distractor stream: real messages from LongMemEval filler sessions and all LoCoMo sessions, shuffled with
  seed 20261210, no message twice, none from any question's evidence sessions. 1,000 is a prefix of 10,000, which
  is a prefix of 100,000; each prefix has a digest;
- the 200 latency queries, the 10 warm-up queries and the 500 messages used as write probes.

## What is measured

One installation holds the **core** (every turn of the 60 questions' evidence sessions, 1,422 messages) and is
grown through the three distractor sizes. At each size, three runs; each run restarts the service and asks 10
warm-up queries first.

- **Evidence recall.** Each question starts a new session exactly as the plugin does (`host.session_context`,
  then `host.prompt_context`). A question counts when every evidence turn LongMemEval marks (or the probe's
  choice turn) is shown in the recall block. The **baseline** is the existing harness's plain retrieval
  (`RawIndex`: BM25 and cosine under the same embedding model, fused by reciprocal rank) over the same stored
  messages, filled to the same number of characters as memBrain's block for that question.
- **Who-said-it errors.** Context lines are labelled by speaker. An error is assistant text shown on a line that
  is not labelled as the assistant's: for the dataset half, any 50-character piece of an assistant turn from the
  question's sessions; for the authored half, the suggested phrase. A wider check looks up every recalled line in
  all stored messages and counts lines written by the assistant but labelled otherwise.
- **Recall latency.** 200 queries, each in a new session, timed in the calling process with a monotonic clock:
  the whole per-message hook (`host.prompt_context`) and the recall request alone (`host.recall`). p95 is the
  190th of the 200 sorted times.
- **Write-to-searchable.** 50 real messages per run: the time from handing one to memBrain until a recall for
  its own words shows it, asked again and again without pause; and the time until the service reports nothing
  left to index for it.

The hook is slower than the recall request because every hook call opens a client, and opening a client
re-validates the installation's bundled database files; both are reported.

`results-step1/` holds the rows of every run, `summary.json`, `tables.md`, every stop record (`stopped-*`) and the
environment (CPU, RAM, GPU, Windows, Python, uv).

## Files

| File | What it is |
| --- | --- |
| `manifest.json` | The frozen plan. `build_manifest.py --check` rebuilds and compares it. |
| `authored_probes.json` | The 7 hand-written who-said-it probes. |
| `common.py` | Question selection, core and distractor stream, digests. |
| `run_step1.py` | Stores, indexes, measures, reports. |
| `run.ps1` | Everything in one command. |
| `results-step1/` | Raw rows and summary of the run reported in `RESULTS-step1.md`. |
