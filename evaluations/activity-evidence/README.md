# Does a report describe something the user actually did?

> Historical experiment at `ec3fa4bd261d37fdb388f697c3aa3b4b59ff90d8`. Use that revision to reproduce this report. The plugin now relies on its host and no longer ships this reader or its weights.

Keep the revised reader **opt-in**. It recognized more English accounts and completed more histories, lost two Chinese accounts, and still missed most unfamiliar actions. We rejected a separate attempt to filter misleading task comparisons.

## Fresh paired reports

Each of 36 [English](actor.json) and 36 [Chinese](fact.json) pairs contains a first-person report and a related message where the action cannot be attributed to the user as an actual occurrence. The independent authors did not see the code, training material or earlier cases. They returned input digests before the runtime was frozen. Each pair got the same synthetic opening report in its own two-turn history, once followed by the positive and once by the negative. The opening uses the labeled purpose and either the same item or a different item before a switch. This controls the prior evidence and makes this an easier task than open-ended recall.

| Measure | Literal only | Previous opt-in | Revised opt-in |
| --- | ---: | ---: | ---: |
| Exact positive and correctly withheld negative | 9/72 | 17/72 | 21/72 |
| Positive target missed | 63/72 | 55/72 | 51/72 |
| Negative target accepted | 0/72 | 0/72 | 0/72 |
| Complete history with exact sources and correct state | 9/72 | 15/72 | 20/72 |
| False history on negative cases | 0/72 | 0/72 | 0/72 |

The previous and revised readers respectively got 12 and 18 of 36 English reports, 5 and 3 of 36 Chinese reports. Eight English positives were gained and two lost. Both lost Chinese positives were previously exact. Of the 13 positive targets with action quotes absent from training labels, exact matches rose from zero to two. No accepted target contained a wrong field on this set. Both versions withheld all 72 negatives, so the study cannot establish improved attribution or retraction safety.

Complete histories went from 11 to 18 in English and 4 to 2 in Chinese. Both opt-in builds extracted 138/144 opening reports exactly. The score requires matching purpose, value, action and mode on both sources, correct ordering and the expected state. A missed opening also costs a history.

[Previous results](prior-result.json) use `3ed79384b7e9317c317eb522031fc9b5e4487ec9`. The [first frozen trial](rejected-result.json) used `01c5127c7f0374976ff165ec641094c634001620`. The [delivery check](current-result.json) at `34c00e572e0cbc500267aab59e27c2ef91b18361` after removing the comparison filter produced identical scores, calls, histories and outcomes on these messages. This repeat is a regression check. It contributes no independent examples.

## Separate stress set

The primary set contained few unfamiliar predicates, so two independent authors created [24 English](predicates-en.json) and [24 Chinese](predicates-zh.json) positive accounts emphasizing uncommon wording. They were asked to avoid common verbs. This probe measures sensitivity only. No weights changed. [Previous](predicates-prior-result.json) and [current](predicates-current-result.json) exact matches rose from 0 to 4 of 48. The old reader got four reports wrong and missed 44. The revised reader got three wrong and missed 41. Only one of its four exact reports was Chinese.

Excluding familiar action labels leaves **2/42 exact** for the new reader and **0/42** for the old one. The new reader extracted the palette knife report in `ve04`, but misclassified stopping use of a flour sifter as a different type of event. A quote can be genuine while its interpretation is wrong. The two studies have no whole-message matches with each other or with training after case folding. Unfamiliar here means an exact action string absent from positive training labels. Pretraining exposure is unknown.

## Rejected comparison change

The [task triples](relations.json) contain 60 equivalent and 60 misleadingly similar pairs. The comparison receives only the two purpose quotes. The original reader linked 48 equivalent pairs and two different pairs. An experimental veto based on alignment of the component embeddings reduced those counts to 31 and zero. It sacrificed 17 correct links to avoid two errors. We removed it, restoring the original comparison in both settings. It can still conflate teaching children and adults to swim (`r08`) and moving dinner earlier and later (`r27`). These decisions are conditional hints. No persistent task equivalences are created.

The prototype's development measurements on older purpose-inference examples had looked favorable. On same-language folds e and f it reduced false links from 11 to 2 and retained 21 of 24 correct links. Its fit and implementation remain in the [trial revision](https://github.com/chriswu727/memBrain/tree/01c5127c7f0374976ff165ec641094c634001620/evaluations/activity-evidence). Decisions about the veto used the first trial, so the task triples now count as development data.

## Model and measurement

[train.py](train.py) expands the preceding synthetic corpus with matched interventions on speaker, factuality, order and predicate using [English](en.json) and [Chinese](zh.json) training material. Its 6,287 accounts include 2,953 positives. A 48-unit hidden layer over frozen multilingual E5 token states predicts role membership and boundaries using 52,568 labeled tokens. Two ridge readouts measure support from the whole message and from the action in context. These thresholds were chosen during development. The resulting scores are uncalibrated. No user-specific training or runtime dictionaries are involved. Version 2 and version 3 source offsets can be read together. Reading never reclassifies an existing source.

On earlier development examples an expanded linear reader extracted 70 reports exactly with five field errors and no unsupported reports. Splitting Han pieces into individual characters in a separate neural prototype produced extra false acceptances in development, so the original tokenizer was retained. Version 3 was fixed before the paired reports were opened. Its weights reproduced byte for byte locally.

Runs used the same WSL2 host, Python 3.12, locked dependencies, pinned local CPU encoder, sequential execution, isolated PostgreSQL and fresh brains. Both arms used only the same generic retrieval cue. Arm order alternated. No target annotations or draft confirmations were submitted. Scoring reads offsets and checks timeline evidence by known event IDs. This does not evaluate search ranking, real chat behavior or consent outside the test flow.

Warm median / p95 for both consolidation calls per two-turn case, in milliseconds, excluding ingestion, startup, transport and inspection are shown below.

| Run | Literal only | Enabled |
| --- | ---: | ---: |
| Previous | 48.71 / 52.87 | 55.99 / 61.77 |
| First trial | 49.89 / 55.27 | 57.28 / 63.22 |
| Delivery check | 61.49 / 71.93 | 69.06 / 75.65 |

The literal control drifted between runs. The within-run difference in medians was about 7–8 ms. Cross-run changes cannot be attributed to the reader alone.

## Reproduction

Use a fresh output directory and the installed pinned model at `~/.cache/membrain/eval-embedding-model`. The default inputs are the original synthetic fixtures. For the previous revision copy the same study directory into its checkout. For the trial use its original runtime and copy the missing fixtures. Keep the reported outputs intact.

```sh
out=$(mktemp -d)
export OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1 PYTHON_DOTENV_DISABLED=1
.venv/bin/python -B evaluations/activity-evidence/compare.py --output "$out/paired.json"
.venv/bin/python -B evaluations/activity-evidence/predicates.py --output "$out/predicates.json"
.venv/bin/python -B evaluations/activity-evidence/audit.py
```

The audit reads the checked-in results and checks their dataset digests, arm consistency and overlap. To retrain separately, run `.venv/bin/python -B evaluations/activity-evidence/train.py` only in an isolated, inactive version 3 source checkout. It overwrites the readout. Native numerical libraries can affect the last digits.
