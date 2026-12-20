# Can a host find an earlier downside before interpreting a new result?

On these eight synthetic cases, the host received the recent choice and the full older comparison in five cases, up from zero. It also received three distracting histories across four unrelated batches. A host still has to decide whether the effects belong together.

## Installed comparison

| Observation | [#93](https://github.com/chriswu727/memBrain/pull/93) | Outcome discovery |
| --- | ---: | ---: |
| Recent choice visible | 2/8 | 7/8 |
| Recent choice with matching local session number | 0/6 | 6/6 |
| Older choice visible | 0/8 | 5/8 |
| Older choice with both exact results and correct target | 0/8 | 5/8 |
| Recent choice and complete older comparison together | 0/8 | 5/8 |
| Older outcome roots on four unrelated pages | 0 | 3 |
| Four review pages, compact JSON characters | 20,537 | 21,987 |
| Warm review median / p95, ms | 20.70 / 28.30 | 19.32 / 29.70 |

Cases 0, 1 and 6 shared words with a prior consequence (lint, alarm, glare). Cases 2 and 3 shared wording with past host cues in Chinese. Case 4 (hot drink) and case 7 (staining) recovered the recent choice through session continuity but missed the older comparison. Case 5 (cold damage) missed both across sessions and languages. See the original [inputs](cases.json) in zero-based order. Shared words sometimes mislead. An unrelated batch mentioning lint, an alarm and glare produced two distracting roots in profile 0 and one in profile 3. These counts measure opportunities for confusion, not decisions by a model.

The older version could only expose the first result. The separate older-choice measure checks discovery independently of that format change. Presence anywhere on the shared page counts, even if another message brought the evidence into view. No correct attribution, causal inference or better downstream advice can be inferred from these counts.

## Method and limits

- Four fresh profiles per arm on the same WSL2 system using Python 3.12.16, the same locked dependencies, embedded PostgreSQL, loopback HTTP and an in-process MCP server. Each profile mixed two cases. A scripted host seeded two past choices with one benefit followed by one cost each, two recent choices and five distractors. Both arms indexed 52 seed entries with zero unconfirmed results.
- The new batch supplied two user statements and three fillers through ordinary turn capture. Six statements reused the recent choice's session. Two came from new sessions. No new annotations, target IDs or comparison answers entered the plugin before scoring. Each page had at most four prior choices or anchors combined. Submitting empty cues left new result text absent from decision context in both arms.
- The cases were written for this comparison after the discovery logic was frozen, before a separate source-order fix. They are small, synthetic and authored by the implementer. There was no independent blind trial, real host model, paid evaluation or release qualification.
- The page size includes instructions and identifiers and grew by 7.1%. Characters are not tokens. Times cover ten identical serial MCP reads per profile after the first read (40 per arm, nearest-rank p95). Startup, indexing and host thinking are excluded. The baseline ran first. The small sequential sample supports no speed claim.

## Reproduction and failures

Run the same [probe](probe.py) from this checkout with each wheel installed separately in an activated environment including the locked embedded extra. Use a task-owned temporary directory and the same working directory for both runs.

```sh
"$VIRTUAL_ENV/bin/python" -IB evaluations/outcome_discovery/probe.py
```

Sum the per-task booleans, per-profile character counts and negative roots separately. Pool the warm samples within each arm. The script starts and stops its own disposable services. Background inference and dotenv loading are disabled.

| Input | SHA-256 |
| --- | --- |
| cases.json | `ebc6ee631597ab09e0d56b9c89baf11be038ecf06f3ccde7c36f461a2e01068f` |
| #93 wheel at `1e2e8c3a35ba0b7106c9ac057a5463a8c191e387` | `94a23c4fffc730d85853d1500fd3d05c07ee85e47e3eb2ab316c812886a6144d` |
| Tested outcome discovery wheel | `0cfb0807c9f1335b83ac62363db86de903606e8a33f63b5091f68368bcfe8389` |

An intermediate source regression run had 405 passes and one failure in `test_complete_and_supplemented_returns_have_identical_sources_and_budget[False]`. After erasure the derived judgment was withdrawn but source order differed. The original timestamps were unavailable. Two controlled cases reproduced an ordering failure when a whole-second UTC string sorted after its fractional successor. Where every source has a sequence, both recall paths now follow recording sequence. The affected suite then passed all 78 checks including the original test and both reproductions. The intermediate build was excluded from the comparison.
