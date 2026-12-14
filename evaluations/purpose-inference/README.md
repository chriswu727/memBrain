# Do two reports describe the same activity?

> **Withdrawn from the runtime.** The optional classifier measured here is a 4-billion-parameter
> instruction model (Qwen3-4B-Instruct). memBrain keeps one model, its own local E5 embedding
> model, and adds no local language model, so the classifier, its download command and its
> launcher pin were removed. The results below are kept as recorded. They describe runtime
> `60c1e644` and can only be reproduced on that commit; `compare.py` needs the removed modules.

On 96 new synthetic pairs, the optional local classifier returned **30 correct conditional hints**
for 48 equivalent activities. The existing E5 comparison returned 15. False hints on the other 48
pairs fell from eight to three. The improvement costs about 4 GB of downloaded files, a substantial
cold start and higher read latency. The default stays on E5.

## Paired results

| Evidence supplied | Expected | Existing E5 | Optional classifier |
| --- | ---: | ---: | ---: |
| Explicit switch | 24 | 8 | 15 |
| Repeated use | 8 | 2 | 5 |
| Stop | 8 | 1 | 3 |
| Conflicting tools | 8 | 4 | 7 |
| Distinct activities, false hints | 48 | 8 | 3 |

Each arm saw the same messages, on separate synthetic brains. Both retained all 192 original
messages. Neither returned a literal history. All links were conditional on the purposes matching.
There were 23 pairs where only the classifier arm was correct and three where only E5 was correct.
Precision among returned hints was 15/23 and 30/33 respectively. Neither arm gave the wrong state
on a correctly linked positive pair.

| Language of the two quoted purposes | Correct hints, E5 → classifier | False hints, E5 → classifier |
| --- | ---: | ---: |
| English | 4 → 8 of 18 | 6 → 0 of 18 |
| Chinese | 11 → 13 of 18 | 2 → 0 of 18 |
| English and Chinese | 0 → 9 of 12 | 0 → 3 of 12 |

The classifier recognized a switch from a seam ripper to scissors to remove temporary stitches
across languages (e037). It correctly separated combining and splitting audio tracks (f002).
**All three false hints were bilingual.** It confused soup with sauce (e040), length with width
(e046), and detecting with repairing broken links (f041). All were presented as uncertain.
The quotes remain available to check. No semantic decision changes a stored preference.

### Where the system loses evidence

The standard cue-only handout extracted 155 of 192 reports. Only 32 of 48 positive pairs had both
reports indexed. The classifier missed two of those (e017 and e047). **16 of its 18 missed links**
had incomplete extraction, a separate problem from comparison. When supplied the reference
purposes directly in a second, binary-only diagnostic, E5 linked 24/48 positive and 11/48 negative
pairs. The classifier linked 45/48 positive and 3/48 negative pairs. The diagnostic bypasses
extraction and cannot be counted as assistant answer accuracy.

[Set E](unseen-e.json) used simple first-person forms and more controlled wording.
[Set F](unseen-f.json) also used conversational forms. Correct links rose from 10 to 21 of 24
in [E](result-e.json), and from 5 to 9 of 24 in [F](result-f.json). Different reviewers authored
the synthetic sets before the final runtime was frozen. Input SHA-256 hashes were recorded before
scoring. The two sets were withheld from the implementation and model selection. Their 192 literal
purposes are distinct within this test. Two phrases had appeared individually in earlier development
pairs (e011, f028). Removing both pairs leaves 14 versus 28 correct links on 46 positives, with
the same false counts. This is evidence of transfer to new combinations, with limited coverage
of conversational style and domains. It does not measure live users, long histories, retrieval
ranking, host tool choice, answer quality or persona development.

## Cost and method

The paired run used runtime `be4ff9aa0e6aedb1cd55e3b265180cac19b21629`, WSL Ubuntu 24.04,
Python 3.12.16, ONNX Runtime 1.31.1, two CPU threads per model, one caller, and isolated embedded
PostgreSQL. The same pinned E5 handled ordinary indexing in both arms. One arm also loaded the
[Qwen3 4B Instruct 2507 ONNX export](https://huggingface.co/onnx-community/Qwen3-4B-Instruct-2507-ONNX/tree/2bdfea4417ee390519508a6bc7dfbc36f3572981)
on demand. No external inference service was used.

Both arms used a stateful host consolidation handout with the same generic cue, no annotations,
and two known event IDs per read. Order alternated by case and read. The script checked complete
originals, exact source IDs, revision, sequence, quoted spans and stability after the first read.
It compared isolated reference purposes only after finishing all automatic reads.

| Milliseconds, pooled median / nearest-rank p95 | E5 | Classifier |
| --- | ---: | ---: |
| Cue write, 96 per arm | 23.37 / 34.72 | 23.71 / 36.39 |
| First read per pair, 96 per arm | 13.78 / 25.15 | 248.02 / 510.40 |
| Three repeated reads per pair, 288 per arm | 13.85 / 23.62 | 252.02 / 434.38 |

Reads include abstentions. The first classifier use in each fresh process took 11.75 s and
19.43 s (e001, f002). The files had already been read for hashing. These are model-cold times
without a forced OS cache flush. Peak process RSS with both arms resident was 12.03 and 11.98 GiB,
including mapped files. This is a measurement of the harness, not an incremental RAM requirement.
ONNX Runtime logged a warning that it skipped constant folding of a large transpose.

The subsequent runtime `adfa418c` changed only the host's timeout handling and installer error
redaction. The extraction and classifier paths measured above are unchanged. A separate loopback
test with a disposable service, embedded PostgreSQL and the real models forced a two-second
read timeout. The host recovered both original reports without interpretation in 2.59 s. A later
deliberate search took 0.42 s and returned the two cited reports with a conditional switch.
This was a single integration check.

## Development record

| First evaluation of each approach | Correct hints, baseline → candidate | False hints, baseline → candidate |
| --- | ---: | ---: |
| MiniLM, `6f03157c`, [A](result-a.json) and [B](result-b.json) | 18 → 15 of 44 | 7 → 4 of 44 |
| Bidirectional NLI, `ac0c2f75`, [C](result-c.json) and [D](result-d.json) | 20 → 22 of 48 | 7 → 7 of 48 |

[A](unseen-a.json), [B](unseen-b.json), [C](unseen-c.json), [D](unseen-d.json) and the
[previous comparison sets](../experience-paraphrases/README.md) became development data.
The final classifier compares the two quotes directly under a single instruction with no examples.
It requires a Yes minus No logit margin of 15, selected on development data. The margin is specific
to this export and prompt. It is not a probability. No E or F case was used to revise the decision.

## Reproduction on Linux

Run with the locked semantic dependencies and a disposable profile containing the verified E5 and
purpose-model files. Use the same runtime checkout for both arms. The output path must be new.
The script starts and stops its own synthetic database. It downloads no weights.

```bash
model="$PROFILE/models/multilingual-e5-small-761b726dd34f"
for group in e f; do
  .venv/bin/python -B evaluations/purpose-inference/compare.py \
    --cases "evaluations/purpose-inference/unseen-$group.json" \
    --model "$model" --purpose-model "$model/purpose-qwen3-4b-2bdfea4417ee" \
    --output "$TEMP_DIR/paired-$group.json"
done
```
