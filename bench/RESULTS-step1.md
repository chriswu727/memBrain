# Bench step 1: memBrain as it is today

Measured 2026-12-10 to 2026-12-11 on commit `3942c717` (`origin/main`), no product change. How it is run and what
is frozen: [README.md](README.md). Raw rows: [results-step1/](results-step1/).

**Short version.** 1,000 and 10,000 distractors were measured cleanly, three runs each. **100,000 was not
reached**: memBrain could not index it in a few hours on this PC. Recall falls with size and is below the plain
retrieval baseline overall; latency misses its target at every size; no who-said-it error was found.

## Evidence recall

Share of questions for which every evidence turn is shown in the recall block that the plugin adds to a message.
Baseline: BM25 plus embedding ranking over the same stored messages, given the same number of characters. The
three runs gave identical recall at each size, so minimum and maximum equal the mean.

| Kind | n | memBrain 1,000 | baseline 1,000 | memBrain 10,000 | baseline 10,000 |
| --- | ---: | ---: | ---: | ---: | ---: |
| update | 15 | 86.7% | 100.0% | 66.7% | 80.0% |
| time | 15 | 66.7% | 66.7% | 60.0% | 46.7% |
| multi-session | 15 | 66.7% | 53.3% | 33.3% | 26.7% |
| who-said-it, combined | 15 | 46.7% | 86.7% | 40.0% | 80.0% |
| who-said-it, LongMemEval half | 8 | 25.0% | 100.0% | 25.0% | 100.0% |
| who-said-it, authored half | 7 | 71.4% | 71.4% | 57.1% | 57.1% |
| all | 60 | 66.7% | 76.7% | 50.0% | 58.3% |

**Who-said-it errors: 0** at both sizes, in both halves, on the automatic path and on the recall tool. No assistant
text was shown under a user label and no suggestion was shown as the user's fact. The LongMemEval half scores 2 of
8 on recall because the automatic path leaves assistant replies out; the recall tool with replies shows 7 of 8.

## Latency and writes

Mean of three runs (minimum to maximum). 200 queries after 10 warm-ups; 50 written messages per run.

| Measure | 1,000 | 10,000 |
| --- | ---: | ---: |
| Recall request p50, ms | 220 (209-226) | 758 (730-794) |
| Recall request p95, ms | 283 (269-303) | 853 (835-886) |
| Whole per-message hook p50, ms | 2,263 (2,205-2,351) | 3,222 (2,826-3,567) |
| Whole per-message hook p95, ms | 2,531 (2,446-2,584) | 3,536 (3,204-3,944) |
| Baseline ranking p50 / p95, ms | 5 / 7 | 6 / 8 |
| Write-to-searchable p50, ms | 279 (278-280) | 827 (817-834) |
| Write-to-searchable p95, ms | 686 (354-1,322) | 2,008 (923-2,659) |
| Written messages never shown within 60 s | 0 of 150 | 4 of 150 |

## Against the targets

| Target | Result |
| --- | --- |
| 100,000 recall at most 5 points below 1,000, and not below baseline | Not measurable: 100,000 not reached. 10,000 is 16.7 points below 1,000, and below baseline at both sizes. |
| Recall p95 under 200 ms | Missed: 283 ms at 1,000 and 853 ms at 10,000 for the request alone; 2.5 s and 3.5 s for the whole hook. |
| Searchable under 2 s | Met at 1,000 (p95 686 ms). At 10,000 two of three runs are over (2,441 and 2,659 ms). |
| Multi-session at least 60% | Met at 1,000 (66.7%), missed at 10,000 (33.3%). |
| Zero who-said-it errors | Met at both sizes. |

## What broke or was skipped

- **Indexing does not keep up.** Storing 9,000 more messages took 4 minutes; indexing them took 6.4 hours
  (1,000 took 15 minutes). The 4-hour limit passed with 67,321 embedding jobs pending, draining at 3.9 jobs per
  second. The statement that picks the next job from `memory_jobs` was the active one in 92 of 150 samples;
  Postgres was busy, the embedding model was not. I let 10,000 finish and measured it cleanly afterwards.
- **100,000 not reached.** With a 1.5-hour cap, 88,500 distractors were stored (storing slowed from 35 to 8
  messages per second) and the service had processed about 22,000 of 90,222 messages, with 125,946 embedding
  jobs pending. One pass on that unfinished store, **not comparable** with the clean sizes because memBrain was
  searching about a quarter of what the baseline ranked: recall 51.7% against 33.3%, recall request p50 2,250 ms
  and p95 2,479 ms, whole hook p95 8,024 ms. A similar pass at 10,000 while it was still indexing is in
  `results-step1/tables.md`.
- **The hook costs seconds whatever the store size.** In a profile on the core-only store, 2.6 to 3.1 s of each
  hook call went to re-validating the bundled database files every time a client is opened.
- **Some written messages cannot be found by their own words.** The 4 at 10,000 were stored and indexed, but a
  recall for their text never showed them. They count as 60 s in the percentiles.
- **One false alarm, checked by hand.** At 10,000 the phrase detector flagged one line on a time question. It is
  a real user message from an unrelated conversation that shares a phrase with an assistant reply. Raw row kept.
- **Interruptions.** The PC restarted during run 2 at 10,000. Indexing had already finished; the run resumed at
  question 38 of 60 and its latency pass started fresh.

## Choices made without asking

- All 53 dataset questions come from LongMemEval; LoCoMo supplies distractors and the baseline code only.
- One installation is grown through the sizes; "three runs" are three measurement passes on the same store, each
  after a service restart. The write runs add 150 real messages per size after the recall runs.
- Distractors are real and unique; LongMemEval-S alone had enough, so the larger file was not downloaded.
- Latency is reported for the recall request and for the whole hook, since the target does not say which.
- "A few hours" was set to 4 per size before the first run. I went past it for 10,000 to get a clean second
  size, and shortened it to 1.5 for 100,000 once the measured rate showed the wait would change nothing.

## Machine

AMD Ryzen 9 9900X3D (12 cores, 24 threads), 31.7 GiB RAM, NVIDIA GeForce GTX 1080 (not used: ONNX Runtime 1.31.1
on CPU), Samsung SSD 860 EVO, Windows 11 Pro 10.0.26300, Python 3.12.16, uv 0.13.6. The only model is memBrain's
own embedding model, multilingual-e5-small int8. No paid model call, no API key.
