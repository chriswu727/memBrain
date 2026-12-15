# Can a later clarification change an inferred priority?

A user can explain a choice without reporting another activity. The installed plugin linked seven of eight such statements to the earlier decisions. One old inference stayed visible despite a change of mind.

## Paired results

| Measure | #91 | First candidate | With receipts |
| --- | ---: | ---: | ---: |
| Original state and ordered evidence before clarification | 8/8 | 8/8 | 8/8 |
| Supporting root offered at the next review | 7/8 | 8/8 | 8/8 |
| Clarification linked | 0/8 | 7/8 | 7/8 |
| Updated state and all ordered sources immediately after review | 0/8 | 7/8 | 7/8 |
| Same check after 42 unrelated messages per brain | 0/8 | 7/8 | 7/8 |
| Same later check starting from only the first original ID | 0/8 | 7/8 | 7/8 |
| All originals including feedback in later `memory_decisions` output | 0/8 | 7/8 | 7/8 |

The earlier plugin retained two mixed and six recurring patterns. The candidate surfaced two confirmations of disputed priorities, two limits, one replacement and two rejections. The other replacement remained recurring. All eight clarifications were absent from the later session opening in both arms.

**Miss, task 5 (zero-based).** “我现在挑面料先看是否容易打理，天然材质已经退居其次。” English translation — “When choosing fabric now I check how easy it is to care for first. Natural materials come second.” The existing speech-act check classified the statement containing “是否” as an inquiry. The service accepted a retrieval cue but declined the feedback link. An older pattern may therefore still influence a later recommendation. The decision rule was left unchanged. After inspecting this miss, we added per-message receipts and reran the candidate as a regression on the same sample. The host received seven linked and one unconfirmed. All 48 output records matched the first candidate after removing the two new receipt counts.

**Removal.** After the later read, the probe erased the first history's clarification in each of four brains. Its text was absent and the other history's original reports were intact in 4/4 cases in both arms. The first history also left the tool output in 4/4 candidate cases. The baseline still displayed that history in 4/4 because it had never linked the clarification. This checks the tool projection, not physical erasure of unrelated evidence.

**Context cost.** Across four clarification reviews the compact JSON handouts plus submissions grew from 17,181 to 19,451 Unicode characters, excluding receipts and protocol framing. The four later decision contexts grew from 3,804 to 4,423 characters in total, about 155 extra per call for two histories. Before clarification both totaled 3,804. These measurements do not estimate tokens, latency or behavior under a large backlog.

## Method and limits

An independent author prepared eight synthetic histories in English and Chinese. The original fixture was held apart until the first two wheels were frozen. The [normalized fixture](blind.json) has SHA-256 `ed6aecf0b0ce6c33845ba4f86beb1d19935a9bf3240e8db91fec639d9785c55d`. Each arm used four fresh profiles, two histories per project, 18 original decisions in total and eight standalone follow-ups. The [probe](probe.py) used the same plugin collection, stateful MCP tools, loopback HTTP service, embedded PostgreSQL and unrelated messages in each arm. Both received the same cues. The scripted host supplied feedback only when the tool advertised it and offered the original root. The baseline had no such operation.

The timeline checks require both the expected state and the exact ordered event IDs. The tool check looks for all original quotes. The host's semantic judgments, including which reason changed, were supplied by the fixture. No model ran. This measures how the plugin handles those judgments. It leaves open whether a live host will identify a change, pick the right original, use the evidence correctly or improve recommendations over time.

## Reproduction

Activate a separate environment for each installed wheel with the locked embedded extra. Run the same script from this checkout. WSL Linux, Python 3.12.16, identical installed dependencies. All 200 packaged files under `membrain` matched the corresponding source and resources for each build.

```sh
"$VIRTUAL_ENV/bin/python" -IB evaluations/priority_feedback/probe.py
```

| Installed wheel | SHA-256 |
| --- | --- |
| #91 (`140d92b49646db307bdcfde487a76b7479b50532`) | `f6d90a39c21afe9d2332847aadcfb5ebd5fc988070d34412f3bc43fd05009b89` |
| First candidate | `3b11cc814ce313d3161cc425cd339a6057a97eacd2fd08de4353b35ba2b30fb3` |
| With receipts | `de18baec2e1bd605b0e69d11ddf6c16ec55fb848e56a771e862f876fd171e8d5` |
| After PR review | `9b3e3fc05f53cf87e8ac5986d7492ae1aeab47a53781c688e6f4695f90e22e70` |

## Follow-up after review

A separate regression reproduced a missing root when an earlier clarification itself was more than 128 events old and the next clarification shared no keywords with the original. The reviewed build loads missing members by criterion key within the existing group limit. With 130 intervening events, the next clarification retained the complete ordered history in all three variants (no earlier clarification, a prior confirmation, or an earlier one-off exception). A count timeout after a successful write also preserves the receipt and reports an unknown remaining count.

The reviewed wheel produced byte-identical output to the receipt build on the eight histories (48 JSON lines, SHA-256 `02ccabff8bafc31bb812ea8d3b2281b6ef2aed82b7d313876679f2760db832db`). The miss remains.
