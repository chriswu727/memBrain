# Experience hints from original messages

A controlled component test on 24 synthetic bilingual histories (62 messages, one per conversation).
The input was prepared separately and frozen before running the comparison.
SHA-256 `481e02ba64914fa66f924d8a768217687887b22b99a313b57b8caa3f75486d30`.
Four cases each target repeated use, an explicit change, stopping, a one-off exception, conflicting reports and abstention.
These are varied phrasings of the same literal purpose within each case. They are deliberately small.

## What the comparison measures

The test supplies the host's interpretation in the fixture. It measures how the service combines those annotations
and checks their sources. It does not measure a host's ability to produce them, retrieval ranking, answer quality
or the accuracy of a current preference. No model ran. A cue-only read has no structured history by design.
An absent hint counts as a match only for the four abstention cases, even when a person could answer from the raw messages.

Both timed arms use the same runtime, synthetic messages and category cues in separate synthetic brains.
The treatment also passes the supplied quotes and modes at review. Both read the same selection by ID with
`experiences=True`. Scoring checks the unchanged messages, state, conversation count in the latest period,
source identities, revisions, sequence numbers, modes and every quote offset. Repeated reads must be identical.

| Final condition | Expected hints shown out of 20 | Wrong hints | Correct abstentions out of 4 |
| --- | ---: | ---: | ---: |
| Ordinary message cues | 0 | 0 | 4 |
| Supplied annotations | 20 | 0 | 4 |
| Existing sourced routine notes | 0 | 0 | 4 |
| Last annotation removed | 0 | 0 | 4 |
| Last annotation and last search hit removed | 0 | 0 | 4 |

The 20 histories cited 52 reports. The separate notes reference gives the existing note reader one verbatim
sourced routine note per message and checks its rendered labels. It produced no labels on these phrasings.
This reference uses different inputs and output formatting and is excluded from the timing comparison.
The [earlier notes evaluation](../choice-evolution/README.md) uses a different corpus.

## A failure the first run exposed

[Initial results](initial.json) use runtime `1745612504f1fbda7de36d70f29c535a4e21b1dd`.
When the final report had neither an annotation nor a search hit, nine histories still showed an outdated hint.
Three retained a correct hint, and twelve showed none. A visible but unannotated report already blocked the hint.

[Final results](final.json) use runtime `a4dcd978e7af3367fc82cd2f9cc4fa4c0ac35e65`.
After inspecting that failure we added a bounded check for the literal purpose in recent private user statements
in the same scope. The same cases are now regression evidence. They are no longer a blind sample.
All twelve hints disappeared in the double-omission probe, including the three correct ones.
The check cannot add evidence or return a missing message. It examines at most the last 128 event positions
after the earliest selected report and at most the first 600 characters of each additional message.
Older omissions, paraphrases, a wrong interpretation with valid quotes and changes in real-world order
relative to recording order remain risks. A passing mention may also suppress a useful hint.

## Cost in this run

Single caller on WSL Ubuntu, Python 3.12, embedded PostgreSQL, semantic model disabled. Times in ms.
A first read is the first read of that case on a running service, with no process startup.
Each case has ten warm reads per arm. Arm order alternates. The p95 uses nearest rank.
The numbers cover service methods only and exclude host inference, HTTP transport, search and rendering.

| Operation | Cue-only median / p95 | With annotations median / p95 |
| --- | ---: | ---: |
| Batch write, 24 per arm | 21.74 / 22.84 | 24.30 / 25.61 |
| First read, 24 per arm | 11.98 / 12.88 | 14.22 / 15.32 |
| Warm read, 240 per arm | 11.82 / 12.77 | 14.37 / 15.35 |

These small histories say little about throughput, disk growth or large collections. Host prompt and output
cost can increase when it returns annotations. This experiment does not qualify real host behavior or a release.

## Reproduce

From a checkout with the locked test dependencies and embedded PostgreSQL installed, run

```bash
D=evaluations/experience-index
out=$(mktemp -d)
.venv/bin/python -B "$D/compare.py" "$D/scenarios.json" "$out/results.json"
```

The harness creates and stops a disposable cluster. It refuses to overwrite a result file.
To reproduce the initial run, use the same script and input in a checkout of the initial runtime.
