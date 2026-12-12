# Automatic interpretation of paired reports

## Independent result

In [32 previously unseen pairs](transfer.json), automatic extraction and local comparison returned five
correct conditional hints for 16 equivalent activities. The other eleven received no hint. All 16 pairs
of different activities received no hint. The cue-only control and literal grouping alone found no links.
Both messages were supplied as search hits in every case. This measured interpretation given the evidence,
without testing retrieval ranking, host tool use or a model's answer.

| Expected relationship | Correct conditional hints | Missed | Wrong hints |
| --- | ---: | ---: | ---: |
| Repeated use | 2 | 2 | 0 |
| Conflicting choices | 2 | 2 | 0 |
| Explicit change | 0 | 4 | 0 |
| Explicit stop | 1 | 3 | 0 |
| Different purposes | 0 | 0 | 0 |

The reader indexed 59 of 64 reports. A stopwatch used to time laps and to measure lap times was linked.
A spreadsheet used to track household spending and a ledger used to record household expenses were missed.
No switch was recognized across these four rephrasings. The absence of false hints on 16 negatives is
limited evidence. Treat each result as a question about the cited reports.

## Method and failures

Each synthetic pair consists of two user statements in separate conversations. Half the pairs in each
set are English and half Chinese. Each fixture was authored separately and fixed before inspecting its
outcomes. The scorer sees the expected state only after reading the timeline. The host simulation sends
the same generic category cue for each message. It supplies no purpose, action, value or mode.
Explicit null disables automatic interpretation for the control. Omitting that field enables it in
the other arm. The same frozen local model embeds both arms' cues. Search hits are fixed by event ID.
The script checks both original messages, verifies each emitted reference and its three offsets,
and separates literal histories from conditional comparisons. These span checks establish source
integrity, not the truth of any semantic interpretation.

| Fixture on first use | Correct hints / equivalent pairs | False hints / distinct pairs | Runtime |
| --- | ---: | ---: | --- |
| [First 40](heldout.json) · [result](initial.json) | 0 / 24 | 0 / 16 | `2083eac0` |
| [Next 36](challenge.json) · [result](challenge-result.json) | 6 / 18 | 2 / 18 | `15e9beb4` |
| [Final 32](transfer.json) · [result](transfer-final.json) | 5 / 16 | 0 / 16 | `135c2cc3` |

The first reader depended on matching objects and missed all rephrasings. Comparing complete phrases
improved coverage but confused reversed translation directions and listening to music versus audiobooks.
The next version rejects rearrangements of identical terms and guards the object of a shared action.
It checks isolated pairs only. A chain of similarities never implies equivalence.

The two earlier sets became development data. On `135c2cc3`, the [first regression](heldout-final.json)
found 7/24 and the [second regression](challenge-final.json) found 8/18. Both produced zero false hints.
These are regressions after inspection. Do not combine them with the independent result.

A subsequent code review found that a teacher's advice in Chinese could be misread as the user's
own change of tool. Runtime `58cf54ba` rejects reported instructions and checks for time expressions
masquerading as purposes in automatic reports. None of the 216 fixture statements triggered these
guards. [Replaying the 32 independent cases](transfer-reviewed.json) returned exactly the same
per-case decisions and source counts. This replay provides the timings below and adds no new cases.

## Paired service cost

The reviewed run used one caller, WSL Ubuntu, Python 3.12, an isolated embedded PostgreSQL cluster,
and the verified multilingual E5 small int8 model with two CPU threads. Both arms used the same
runtime and settings on separate synthetic brains. The order alternated by case and read.
The model was prewarmed. The first read of each case excludes process startup. Five warm reads per
case had to match that case's first response. Numbers are median / nearest-rank p95 in milliseconds.

| Operation | Cue only | Automatic |
| --- | ---: | ---: |
| Write two cues, 32 batches per arm | 23.01 / 24.70 | 25.12 / 26.15 |
| First timeline read, 32 per arm | 11.12 / 12.76 | 14.20 / 17.96 |
| Warm timeline read, 160 per arm | 11.21 / 12.19 | 14.21 / 17.89 |

These timings exclude the handout, search, HTTP, prompt construction and answer generation.
The literal-only score is a view of the automatic response and has no separate timing.
No paid model or subscription evaluation was run.

## Reproduce

Use the checkout at the indicated runtime with locked test dependencies and the pinned local
embedding files already installed under `~/.cache/membrain/eval-embedding-model`. Run the same
script and fixture from the evaluation directory, with the checkout as the working directory.

```bash
D=evaluations/experience-paraphrases
out=$(mktemp -d)
.venv/bin/python -B "$D/compare.py" "$D/transfer.json" "$out/results.json"
```

The script checks the model files, records runtime and input digests, creates a temporary cluster,
stops it and refuses to replace an existing result. For a historical checkout, copy the script and
input into a separate test directory and set `D` to that directory.
