# Sourced choices across conversations

A paired, model-free test of what a host **explicitly tells the reader** about earlier reports. On the last 24 previously unseen cases the new reader gave two additional correct recurrence hints. It missed eight of ten repetitions and all six unresolved alternatives. **The main remaining problem is coverage.** The result does not measure downstream answers, autonomous extraction of notes, general recall, personality or release readiness.

## Design

Independent test writers produced short synthetic English and Chinese user reports, one conversation per turn. The implementation did not see a new set until its candidate was frozen. A simulated host wrote one verbatim routine note citing each message. Both readers used the same 124 synthetic brains in embedded PostgreSQL, containing 309 original user messages and their 309 notes. No model, embedding service, network provider or existing user profile was involved. The readers were baseline `3673be61` and runtime `ce31f259`.

The scorer checks the returned original messages and the presence of every note and source in the listing, then reads the hints on the rendered lines. A correct positive requires the expected state, at least two distinct linked messages with correct note IDs, and the expected literal value on the anchor turn when applicable. The value check is substring based. Both readers showed all the originals through their notes. Ordinary unannotated text can still let a human or a model infer a change. A missed hint does **not** imply a wrong downstream answer.

| Final replay by set | Cases | Baseline correct | Candidate correct | Candidate incorrect hints |
| --- | ---: | ---: | ---: | ---: |
| First everyday reports | 26 | 7 | 8 | 0 |
| Freer everyday language | 20 | 4 | 4 | 0 |
| Repeated object named | 30 | 6 | 11 | 0 |
| Explicit changes | 24 | 6 | 11 | 0 |
| Repetition markers | 24 | 8 | 10 | 0 |
| Total | 124 | 31 | 44 | 0 |

The last set was unseen when `4e37d4f1` first ran it. All 124 are regression cases for the final reviewed reader. The 31 correct baseline cases all required abstention. The candidate retained those 31 and matched 3/26 patterns, 4/21 switches, 6/20 stops and 0/26 unresolved alternatives. It abstained on the other 80 positive cases. Giving either reader credit for a generic wording caution on an unresolved choice raises the comparison from 31 vs 44 to 42 vs 55. The sample is too small to infer that incorrect hints cannot occur.

## What failed along the way

* `a76b6d3f` on the first 26 unseen cases tied the baseline at 7. None of the 19 positive cases produced the expected explicit hint.
* `bb8b0c1f` on 50 new cases tied at 10. It reinforced bananas despite a report of oranges in between. The missing middle report had a different word order. The fix vetoes reinforcement when other notes may qualify the purpose. This case now elicits abstention, still short of the requested uncertainty signal.
* `2bbea353` on 24 new change cases scored 11 vs 6. Five new correct hints concerned explicit switches or stops. On its 100-case replay the score was 34 vs 23.
* `4e37d4f1` on the last 24 new cases scored 10 vs 8. One useful case linked two reports of choosing the same material to carve stamps. No positive case in the freer 20-case set received an explicit state.

Independent review then found that avoiding a tool could be mistaken for using it again. `7cb1eff8` requires an affirmative action and matched 45/124 on replay. Review also identified future intentions and third-party beliefs. With those guards `ce31f259` matched 44/124. It abstained on a genuine switch followed by a statement of future use. The review counterexamples are separate regression tests in `tests/test_choice_evolution.py`. None of the replays constitute new blind tests.

[Results](results.json) retain per-run runtime identities, aggregate counts, individual emitted hints, warnings and timings. In [cases.json](cases.json) the prefixes `holdout_`, `sealed_`, `transitions_` and `recurrence_` identify the four rounds. Older run IDs predate the corresponding prefix.

## Cost of listing and rendering notes

Same WSL machine, Linux filesystem, Python 3.12, embedded PostgreSQL, semantic retrieval disabled, one request at a time, no connection pooling. The two persistent reader processes alternate order. The timer includes the database read, source checks and rendering at a 25,000-character budget. It excludes seeding, process initialization and IPC. Each scenario has only a few reports. Neither a large-store test nor a cold server startup was measured.

| Per reader | Baseline | Candidate |
| --- | ---: | ---: |
| First call in the reader process, ms | 116.96 | 140.11 |
| First read of each case, median / p95 ms (124) | 11.05 / 12.16 | 11.40 / 15.20 |
| Warm median / p95 ms (1,240) | 10.85 / 12.03 | 11.41 / 14.98 |
| Mean rendered characters | 1,030.7 | 1,032.5 |

The extra evidence checks have a measurable tail cost. Warm p95 rose about 2.95 ms. This is a latency regression in this path. These figures say nothing about end-to-end chat latency.

## Reproduce the final comparison

Use the locked development environment at this revision. From the repository root, make a disposable directory and extract the comparison source into it. The script provisions and stops a temporary synthetic database. The output includes full synthetic reports and random IDs. Keep it out of the repository.

```sh
scratch=$(mktemp -d)
mkdir "$scratch/baseline"
git archive 3673be61266b04f39fe6dab060ffb7bf5df32f7f src/membrain src/agent_memory architecture/memory-contract.schema.json migrations | tar -x -C "$scratch/baseline"
cp evaluations/choice-evolution/{compare.py,grade.py,cases.json} "$scratch/"
.venv/bin/python -B "$scratch/compare.py" "$scratch/cases.json" "$scratch/result.json"
.venv/bin/python -B "$scratch/grade.py" "$scratch/result.json"
```
