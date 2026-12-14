# Inferring activities and tracking returns after a stop

> Historical experiment at `3ed79384`. Use that revision to reproduce this report. The plugin retains source-based history reconstruction and no longer ships the optional reader.

Two questions need separate controls. Can memBrain recover more first-person reports without a host supplying their meaning? Can a history distinguish repeated use after a stop from a single return, given the same reports?

**Decision.** Leave local activity inference off by default. The new reader recovered 15 additional reports exactly but made 10 other new extractions with an error or no supporting account. Five more histories were correct and three new histories were misleading. The history change works independently of inference and is enabled for ordinary reports.

## First evaluation on new inputs

The English, Chinese and adversarial sets were authored independently of the implementation, without access to the code or earlier evaluation sets. Inputs were held apart until runtime commit `e79659d27069d6baec3989a09cc752f9fa4478dd` was frozen. The [first run](blind-result.json) includes checksums, per-case scores and the incorrect extractions. These are synthetic examples with author-provided labels. They are now public regression data. Do not reuse them to claim independent generalization after tuning.

| Measure | Literal reader | Literal plus local inference |
| --- | ---: | ---: |
| Exact reports among 127 positives | 50 (39.4%) | 65 (51.2%) |
| Wrong fields on positives | 3 | 9 |
| Missed positives | 74 | 53 |
| Reports on 92 negatives | 0 | 4 |
| Exact among all accepted | 50/53 (94.3%) | 65/78 (83.3%) |
| Complete, exact histories with the right state out of 40 | 4 | 9 |
| False hints on 24 histories that should have none | 0 | 3 |
| Correct decisions including withholding | 28/64 | 30/64 |
| Warm consolidation median / p95 per case | 49.38 / 59.26 ms | 57.99 / 68.99 ms |

- [English](english.json) yielded 37 → 47 exact reports out of 62 positives. Correct histories rose from 3 to 7 out of 20, with two false hints on 12 negative histories.
- [Chinese](chinese.json) yielded 13 → 18 exact reports out of 65 positives. Wrong fields rose from 3 to 8. Correct histories rose from 1 to 2 out of 20, with one false hint on 12 negative histories.
- The [80 standalone negatives](adversarial.json) account for two of the four unsupported reports. The local reader missed a retraction in `n08` and treated a pending purchase as use in `n09`.

The nine successes include seven same-purpose histories and two conditional comparisons. Conditional hints also confused measuring water for seedlings with measuring rainfall (`en22`) and keeping a culture warm with cooling it (`zh23`). The third false hint, `en27`, treated a brother's switch as the user's. Correct offsets cannot establish who acted or whether similar descriptions have the same goal. A net two additional correct decisions on 64 histories is weak evidence for overall improvement. Most positive histories still produced no hint.

### How new were the examples?

A [post hoc overlap check](novelty.py) uses the saved scores and compares positives with training and development inputs. Run `.venv/bin/python -B evaluations/semantic-activities/novelty.py` from the root. Rows overlap.

| Subset of positives | Count | Exact, off | Exact, on |
| --- | ---: | ---: | ---: |
| Neither the full purpose nor the value occurs in earlier text after case folding | 102 | 40 | 53 |
| Unseen wording after masking those two arguments | 70 | 10 | 19 |
| Both conditions | 57 | 9 | 17 |
| Action quote absent from earlier action labels | 2 | 1 | 1 |

The wording check replaces both argument strings with a placeholder in the whole message, folds case and collapses punctuation and whitespace. Surrounding context alone can make wording new. This supports some transfer to new objects and purposes. All 15 gains used familiar action labels, and the sample gives little information about unfamiliar predicates. No results from this analysis were used to train or select weights.

### What was measured

Each arm used the same build, local int8 multilingual E5, isolated PostgreSQL cluster and sequential workload on WSL2. Each case and arm got a fresh brain, with one conversation per message. The starting arm alternated. Both sent only the cue `user routine` through the stateful host consolidation flow. No gold annotations, candidate confirmations or chat models were supplied. The optional path ran 138 times. Stored half-open offsets were decoded against the original text. Exact matches require purpose, action, value and mode. A complete history needs all sources in order and the correct state. Both same-purpose histories and conditional comparisons are counted, with separate breakdowns in the JSON.

Timing covers the two in-process consolidation calls per case after warm-up, including the cue write. It excludes ingestion, startup, transport, timeline inspection and grading. The timeline uses known event IDs. This does not measure retrieval ranking, answer quality, cold start, long-term storage growth or user outcomes.

## Separate control for evolution

The [12 new histories](longitudinal.json) use 47 deliberately literal messages. The [prior build](prior-long-result.json) at `fe171288a3c603ab4ad8dbab896a60097aefdae1` got 6/12 final states right. The [current build](long-result.json) got 12/12 with either setting. All three arms extracted all 47 reports exactly. Neither current arm invoked local inference. The six gains were repeated returns after a stop. The other cases cover a single return and switching before a later stop. This small controlled result isolates the history logic. It says nothing about recognizing new wording.

The runtime recomputes transitions from visible sources. Tests also check repeated reports in one conversation, exceptions, unresolved alternatives, and removal of support after erasure. See the [reference](../../docs/reference.md) for the opt-in switch and source metadata.

## Training and reproduction

[fit.py](fit.py) fits ridge readouts over the frozen encoder's token features. Training uses [examples](positive.json), [contrasts](contrast.json), [paired contexts](contexts.json), previously annotated experience-index scenarios and weak labels from purpose-inference folds a, c, d, e and f. Those older folds count as training data here. The message gate used 1,908 examples. The action gate also saw counterfactual subjects and modality changes for a total of 2,788. The span model used 24,446 labeled tokens. The scores are uncalibrated. Runtime weights are fixed and never trained on live messages.

The earlier activity-review data served as development data. The [initial version](initial-development-summary.json) found 49 exact reports with three wrong history states. The [final development run](development-result.json) found 47 with one wrong state, compared with 19 and one for the literal arm. These results were used for design decisions and are excluded from the fresh comparison.

Run from a clean checkout with the locked Python 3.12 environment, embedded PostgreSQL and the pinned local model installed under `~/.cache/membrain/eval-embedding-model`. Choose a fresh output directory.

```sh
out=$(mktemp -d)
export OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1 PYTHON_DOTENV_DISABLED=1
.venv/bin/python -B evaluations/semantic-activities/compare.py --output "$out/paired.json"
.venv/bin/python -B evaluations/semantic-activities/compare.py --longitudinal --output "$out/long.json"
.venv/bin/python -B evaluations/semantic-activities/compare.py --development --output "$out/dev.json"
```

For the previous runtime control, copy the two comparison scripts and `longitudinal.json` into their matching paths in a separate checkout of the prior revision and run with `--previous`. The JSON includes the runtime manifest digest and model identity. Use the shipped weights for comparison. Running `.venv/bin/python -B evaluations/semantic-activities/fit.py` in an isolated, inactive development checkout overwrites the weights, and native math libraries can affect rounding.
