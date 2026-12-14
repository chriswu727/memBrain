# Cross-batch evidence recovery

Run the same [probe](../cross_batch_handoff.py) from this revision with each isolated installed `[embedded]` wheel. Use the repository constraints, Python 3.12, and a temporary root. The probe starts and stops a synthetic brain on loopback. No agent session, model, API key or personal profile is needed.

```sh
for sample in initial held_out fresh
do
    "$VIRTUAL_ENV/bin/python" -IB evaluations/cross_batch_handoff.py "$sample"
done
```

Each sample contains four changes and two near misses. Each cohort has three original reports in separate sessions, a review, three later reports and a second review. Two neutral messages per batch trigger the usual five-message reminder. A new MCP server handles each review. Roles and distinct cues are scripted. The host requests a link only for a related pair whose earlier text the tool actually supplied. No links are requested for controls. Search once from each direction in a later conversation. A hit requires both originals and an explicitly tentative switch. Two directions on one pair are correlated.

WSL Linux, Python 3.12, embedded PostgreSQL, identical inputs and default prompt budgets. The baseline is `b43956de01d51e054086c08f94373ed1bebdc015`. Each column counts queries except the last, which counts changes shown at session start.

| Set | Baseline hits | First candidate exposed to this set | Final hits | Final unwanted pair or switch on controls | Final session switches |
| --- | ---: | ---: | ---: | ---: | ---: |
| initial | 0/8 | 0/8 | 8/8 | 0/4 | 4/4 |
| held_out | 0/8 | 4/8 | 8/8 | 0/4 | 4/4 |
| fresh | 0/8 | 6/8 | 6/8 | 0/4 | 3/4 |

Only **fresh** was unseen when the final runtime was frozen. The initial run exposed a compound predicate split by word order. The second exposed longer verb quotes including a connector. Both became development sets. In fresh, both versions accepted 10 of 12 reports and retrieved the direct original on 12 of 12 queries. The unpaired change concerned wireframing. The host included a frequency modifier in the action quote and the literal reader anchored the verb later. That earlier report could not be offered. None of the 12 queries returned a report from another pair. Mean rendered context across the eight positive queries grew from 551.625 to 736.375 Unicode characters. Review handouts used at most 150 extra characters of prior source text in this sample. No latency measurement was made.

This tests whether the plugin preserves and recovers supplied judgments. It cannot estimate how often an actual host chooses the right link or even calls the tool. A host that supplies a wrong link can still mislead. These small samples do not establish general recall accuracy.

| Wheel | SHA-256 |
| --- | --- |
| Baseline | `79989d42b2b1739520df18372c9459de9fb79aa9d1979b5f2dcf82b989c06f17` |
| Final | `49e25e20d6c46dfd2cb3a67b04de4e501bb75b80fbcc9ba8ee96b98bcefd2d74` |
