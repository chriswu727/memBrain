# bench: a frozen benchmark for memBrain

Step 1 measures memBrain as it is, before any product change. Nothing under `src/` is touched and no model is
called except memBrain's own embedding model. Results: [RESULTS-step1.md](RESULTS-step1.md).

## Run it

The PowerShell script checks the frozen baseline. For a later product commit, use the Python command
with `--product-commit` below.

```powershell
powershell -ExecutionPolicy Bypass -File bench\run.ps1 -RunDir D:\membrain-bench-step1-run
```

The script downloads the two datasets if they are missing, checks them against `manifest.json`, and then stores,
indexes and measures each size, resuming where an earlier call stopped. The same steps by hand:

```sh
uv sync --frozen
uv run --frozen python bench/build_manifest.py --data DATA_DIR --check   # the datasets give the frozen plan
uv run --frozen python bench/run_step1.py --data DATA_DIR --out RUN_DIR --results NEW_DIR  # RUN_DIR outside the repository
uv run --frozen python bench/run_step1.py --out RUN_DIR --report --results NEW_DIR_2       # rows -> a new directory
```

`RUN_DIR` holds a throwaway installation with its own database; delete it afterwards. The run stops by itself when
storing and indexing one size takes more than `--ingest-limit-hours` (4) or the disk has less than 2 GiB free, and
keeps what it measured. When it stops for time, it takes one extra pass on the store as it stands and reports it
apart as "not clean" (`partial-*`); when it stops for disk space it takes no extra pass and writes nothing more.
Calling it again with a longer limit resumes the same size. On the PC of step 1, 10,000 distractors needed 6.4
hours of indexing and 100,000 was not reached, so expect the default call on that commit to stop at 10,000.

The product commit is the last change on the first-parent history outside `bench/`, `tests/` and
`.github/workflows/`. A change to the runtime, dependencies, migrations or imported evaluation helpers
requires a new product commit. To measure it with the same frozen plan, name that commit and give it
its own run and results directories.

```sh
uv run --frozen python bench/run_step1.py --data DATA_DIR --out RUN_DIR_2 --product-commit SHA --results bench/results-step2
```

## What protects the results

- **One run directory, one run.** `RUN_DIR/run.json` records the product commit, the manifest, the mode (full or
  pilot), the runner's procedure number and an id of its own. A call that differs in any of the first four is
  refused, as is a directory that holds anything but a downloaded model and no `run.json`: rows and "done"
  markers are resumed by name, so they must never be picked up under another label.
- **The installation only grows.** `RUN_DIR/sizes.json` keeps the sizes the directory is grown through; a later
  call may continue the list but not change it. A size that was stored but not measured before a larger one was
  stored (an `--ingest-only` call does that) is refused rather than measured on the larger store.
- **An extra pass is never continued.** Each stop of an unfinished size gets rows of its own (`-partial`,
  `-partial-2`, ...), so one moment's rows are never paired with a later moment's status.
- **Separate directories.** `--data`, `--out` and `--results` may not be the same directory or lie inside one
  another, and `--results` may not be `bench/` or the repository.
- **A report never replaces or removes anything.** `--results` has no default and must name a directory that
  does not exist or is empty; a directory that holds files is refused and left as it is, whichever run wrote
  them. The report is written into a fresh directory beside the target and renamed to it only when every file
  exists, so a report that fails leaves nothing half-written and loses no earlier result. Reporting again means
  naming another directory; `run.ps1` does so with a timestamp. `report-files.json` in each results directory
  records the run it came from and the files written. `bench/results-step1` holds step 1's committed results and
  is never written by the runner.

## Procedure 2: what changed after step 1, and what that means for comparisons

Step 1's rows (`results-step1/`) were measured with procedure 1 and are kept as they are. Procedure 2 differs in
four ways; compare a procedure 2 run with step 1 with these in mind.

- **The baseline searches the write probes too.** Each size's write passes store 150 real messages. Procedure 1
  left them out of the baseline's index, so at 10,000 the baseline searched 150 fewer messages than memBrain
  (300 fewer at 100,000); the 1,000 size was not affected. Procedure 2 adds the probes the installation holds to
  the baseline. Step 1's 10,000 baseline figures therefore had a slightly easier task than memBrain's.
- **The recall tool is also measured as the tool server calls it.** Arm `T` (kept) asks for recall with the
  assistant's replies but not as a deliberate search and without notes. The plugin's tool makes a deliberate
  search (relevance only, no preference for recent messages) and shows matching notes; the new arms `T_tool` and
  `T_tool_replies` make exactly that call, without and with `my_replies`. Step 1 has no figures for them.
- **Indexing time says whether it is clean.** `embed_seconds` is wall-clock time since storing ended. When a size
  was stopped and resumed, it includes the time the run was down and the extra recall pass taken on the unfinished
  store (step 1's 10,000: 6.4 hours, resumed once, so not a clean figure). Procedure 2 also records
  `index_calls`, `index_wait_seconds` (time spent only waiting for indexing), `recall_passes_while_indexing` and
  `index_time_clean`, and `tables.md` shows them.
- **A storing that was resumed is marked** (`storing_resumed_from`): its `store_seconds` cover the last call only.

## Procedure 3: independent write timings

The runner now polls the index while it searches for each write. Both clocks start when the message is handed
to memBrain. Only responses received within the same 60-second window count. Earlier procedures waited for a
match or timeout before checking the index, so their `indexed_ms` included the search wait. Keep those results
under their original procedure and use a new run directory for this one.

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
