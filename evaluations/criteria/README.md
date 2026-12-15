# Reasons behind independent choices

A host can preserve a possible priority across tasks and qualify it when a contrary decision arrives. This test measures what actually reaches the next prompt when the host has already made the right comparisons. It does not measure how often a live agent recognizes those connections or improves its answers.

## Comparison

A separate author prepared [eight histories](blind.json) before the runtime was frozen. The implementation did not see their contents before the freeze. Four histories are in English, two in Chinese and two switch languages. The fixture contains synthetic user messages, purpose, action, choice, mode, retrieval cue, reason and stance in that order. Its original SHA-256 was `8805031e085124367a09a73ad07c33a0a41d2e9a39988799fbfb5d045b0c3349`. The checked-in JSON has the same values with normalized formatting.

Each fresh brain receives two interleaved histories. First the user reports two different decisions in separate sessions. A later review adds one report per history. Two histories add support, two contradict the tradeoff, two describe a one-off exception and two introduce an unrelated decision. Both wheels get the same messages, cues and full task annotations. Only a handout supporting criteria gets the reason quotes and direct links. The scripted host must see the original in the later handout to extend it. Unrelated decisions get no link. They test separation after that judgment, not whether a host can detect irrelevance.

The [probe](probe.py) searches with the first cue alone, without event IDs. Completeness requires every relevant original in the resulting prompt. A separate API check requires exact source IDs in order and the correct state. A supplied cue can share terms with the original. This is a small test of evidence reconstruction with good initial retrieval.

| Outcome, out of eight histories per phase | #89 first | Candidate first | #89 later | Candidate later |
| --- | ---: | ---: | ---: | ---: |
| First original in prompt | 8 | 8 | 8 | 8 |
| All relevant originals in prompt | 0 | 8 | 0 | 8 |
| Expected tentative hint in prompt | 0 | 8 | 0 | 8 |
| Foreign report in prompt | 0 | 0 | 0 | 0 |
| Exact criterion from full ID selection | 0 | 8 | 0 | 8 |
| Exact criterion from one original ID | 0 | 8 | 0 | 8 |

Both wheels indexed all 24 reports. All eight roots were available in the later candidate handouts. After the second review the candidate returned four recurring, two mixed and two exception readings. For example, a choice prioritizing shared presets over avoiding fees qualified two earlier decisions to avoid subscriptions. New session openings contained eight hints in each phase across four profiles, compared with zero before this change. No standing preference was written.

## Cost and limits

| Total Unicode characters, both phases | #89 | Candidate |
| --- | ---: | ---: |
| Eight review offers and submissions, compact JSON | 32,362 | 38,187 |
| Eight fresh session openings | 17,504 | 21,922 |
| Sixteen recall prompts | 8,678 | 15,739 |

In the later phase the eight recall prompts grew from 4,339 to 8,431 characters. These figures include the extra cited messages. They do not measure token billing, latency or production capacity. The original context bounds still apply. A missing root, a competing same-task history, blocked evidence, a long history or a tight prompt budget can withhold the interpretation. The probe does not exercise a large backlog. Separate regression tests cover loss of evidence, including removal of a counterexample.

## Reproduction

Run the same probe and fixture with each installed `[embedded]` wheel in its own active virtual environment. This comparison used WSL Linux, Python 3.12.16, identical locked dependencies, sequential synthetic profiles, real loopback HTTP and PostgreSQL, stateful MCP and default context budgets. No model or subscription evaluation ran.

```sh
"$VIRTUAL_ENV/bin/python" -IB evaluations/criteria/probe.py
```

| Installed wheel | SHA-256 |
| --- | --- |
| #89 (`28fe8beb381fa50f206181f5c0d19667705220ae`) | `f3f2ce69d89efccb7d7bd75a0de3194398618d3d342dde2d058fca5917917dbe` |
| Candidate | `faa1e124009d140c133c7e10893b1c011d9b8ba4311949ffab68b499209db875` |

The [previous report](../reconsideration/README.md) used a build made before its README edit. Rebuilding #89 with the earlier README reproduced that digest. Only wheel METADATA and RECORD differed. All 196 baseline and 198 candidate package files matched the respective source trees and packaged resources.
