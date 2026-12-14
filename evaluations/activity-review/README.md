# Reviewing reports of use in context

A host that already indexes earlier messages can check a proposed reading, correct it with three quotations, or veto it. The service binds confirmation to the exact draft and source. It stores the same disposable offsets as for a host annotation. A candidate alone never authorizes an experience. These measurements use scripted tool responses and synthetic messages. No chat model took part.

## Results

On the two paired sets, supplying the same reference annotations produced **57 complete pairs out of 60**, up from 53. Correct literal histories plus correct conditional hints rose from 46 to 49. The gain was confined to the first set. The new transfer set was flat in aggregate. **No gain in autonomous extraction was demonstrated.** Returning just a category cue produced the same 19 exact readings across 152 positive messages and lost one correct history.

| Input and response | Exact messages | Both exact | Correct literal histories | Correct conditional hints | Wrong states |
| --- | ---: | ---: | ---: | ---: | ---: |
| 36 pairs, baseline cues | 19/72 | 1 | 2 | 1 | 1 |
| 36 pairs, current cues | 19/72 | 1 | 1 | 1 | 1 |
| 36 pairs, confirm every draft | 23/72 | 1 | 1 | 1 | 1 |
| 36 pairs, baseline reference fields | 67/72 | 31 | 19 | 8 | 0 |
| 36 pairs, current reference fields | 71/72 | 35 | 22 | 8 | 0 |
| 24 transfer pairs, baseline cues | 0/48 | 0 | 0 | 0 | 0 |
| 24 transfer pairs, current cues | 0/48 | 0 | 0 | 0 | 0 |
| 24 transfer pairs, confirm every draft | 11/48 | 1 | 0 | 2 | 1 |
| 24 transfer pairs, baseline reference fields | 46/48 | 22 | 11 | 8 | 0 |
| 24 transfer pairs, current reference fields | 46/48 | 22 | 12 | 7 | 0 |

A correct state can coincide with an inexact quotation. Of the two correct conditional hints from blind confirmation on transfer, just one had two exact readings. Every pair describes the same activity, so this test cannot estimate the false-link rate for unrelated activities. The 20 negatives below test extraction only.

| Multi-sentence messages | Exact of 32 | Wrong fields | Missed | False acceptances of 20 |
| --- | ---: | ---: | ---: | ---: |
| Cues on either build | 0 | 0 | 32 | 0 |
| Confirm every draft | 19 | 1 | 12 | 6 |
| Reference fields on either build | 28 | 0 | 4 | 0 |

Blind confirmation is deliberately unsafe. It accepted retractions, scripted speech and messages containing competing activities. This is why confirmation requires an affirmative response to a specific draft. A host can still get it wrong. Withholding all drafts from automatic indexing leaves these errors out of the cue-only path.

## Where the results changed

- A draft of the change required exact agreement with the whole literal purpose. It rejected valid host readings when incidental details surrounded an activity. Only 58/72 reference annotations survived. The [initial run summary](initial-summary.json) records this failure. The final check allows a shorter quote only within its original role. An activity cannot be taken from the tool, or a replacement from the previous choice.
- On the [first pairs](heldout.json), reference inputs recovered three additional literal histories and one conditional hint. The common action check also withheld a valid conflict in g07 because the actions were worded differently. That same loss affects cue-only use. The literal reader still included a grammatical particle in a tool name in g29, obscuring a stop.
- The [multi-sentence set](sealed-multi.json) and first pairs were sealed before the first run and inspected before the revision. The [transfer set](transfer.json) was generated separately and kept unseen until the revised runtime was frozen. With reference inputs, t08 gained a history by separating a location from a tool. In t22 a sentence-level choice disagreed with the annotation and cost a valid comparison. No case-specific exceptions were added.
- The next evidence needed is an independent host reading of complete messages, including retractions and near-misses, scored separately from matching the resulting activities. None of these figures measures answer quality, real-host adherence, or long-term behavior.

## Method

[Baseline](baseline.json) uses integration commit `fb1eadc2`. [Current](result.json) uses the package fingerprint recorded in that file. Both runs used the same frozen dependencies, local multilingual E5 model, WSL environment, synthetic inputs, single caller and isolated embedded PostgreSQL. Input checksums are in both records. The runner creates a new brain per case and arm, records each message in a separate conversation, makes both calls to the stateful host function in process, and reads the timeline with the known event IDs. It checks the resulting database offsets against the original text. No search ranking or chat response is scored.

All arms returned the same nonempty category cue. The stress arm confirmed every offered candidate and otherwise used the cue alone. Neither used reference answers as input. The diagnostic arm explicitly supplied reference fields or a veto, measuring how much a correct host can convey. Exactness requires agreement on action, purpose, choice and mode. State scoring separates literal histories and conditional E5 comparisons. The model files were verified locally and the encoder and one consolidation were warmed before timing. Arm order alternates by case within each build.

Across the same 112 batches, the baseline and current cue-only median/p95 were 57.61/73.53 ms and 52.18/65.65 ms. On the current build confirming all drafts measured 52.19/70.42 ms. The timed interval covers both tool calls and scripted response construction. It excludes recording, timeline reads, model reasoning, startup and transport. The builds ran sequentially, with one observation per case and arm. No speedup claim or cold-start estimate follows from this run.

## Reproduction

With the project's frozen environment, embedded PostgreSQL and the existing local E5 installation, run from the checkout root

```sh
OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1 .venv/bin/python -B evaluations/activity-review/compare.py --gold --output /tmp/activity-results.json
```

Use a fresh output path. For the earlier build, copy this evaluation directory to the same location under a separate checkout of `fb1eadc2` and add `--baseline`. The benchmark needs `tests/test_timeline.py`, which Git source archives omit. The script starts and stops only its disposable database.
