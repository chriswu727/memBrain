# Remembering a decision and what happened later

A person used a headlamp to mend a net and a page clip while playing cello outside. Later they described working with both hands free in each case. They never said they preferred hands-free tools. The installed plugin can now bring those four statements together as evidence for a future decision when the host recognizes the common practical result.

## What changed in the evidence

| Check | #92 | New, separate results | New, compared results |
| --- | ---: | ---: | ---: |
| Choices indexed and offered at the next review | 16/16 | 16/16 | 16/16 |
| Result linked to the correct choice with the supplied direction | 0/16 | 16/16 | 16/16 |
| Expected combined state and exact ordered sources | 0/8 | 0/8 | 8/8 |
| Same combined check after 42 unrelated messages per brain | 0/8 | 0/8 | 8/8 |
| Later reconstruction starting with only the first choice ID | 0/8 | 0/8 | 8/8 |
| All four original statements in the later decision tool output | 0/8 | 4/8 | 8/8 |

In the comparison arm three histories showed repeated benefits, two showed repeated costs and three showed both. The separate arm correctly left each pair independent. Each brain then had four examples competing for three places in the tool output. The comparison arm needed two places. After the unrelated messages none of the tested originals appeared in any session opening.

In four separate brains, erasing the last result in the first compared group withdrew all four of that group's quotes from the decision tool and kept all four in the other group in 4/4 cases. The erased text was absent in all three arms. This checks the decision view. Independently recorded choices remain subject to their own retention controls.

## What the host supplied

All arms received the same user messages, full choice annotations and category cues. The earlier release has no operation for a separate result. The new arms supplied the exact later statement, the corresponding choice ID and a scripted judgment of benefit or cost. Only the third arm also named the first choice with `compare_to` when submitting the second result in each pair. The service derived the state, checked permissions and reconstructed the linked originals. The comparison requires the exact four event IDs in order, both result targets, both directions and the expected combined state. The tool column checks literal presence of all four quotes.

This tests what the plugin can retain and reconstruct given those decisions. A live host still has to recognize the result, choose the correct target and judge whether two effects are comparable. The plugin cannot verify semantic correctness from a quotation. No model ran, no answer was graded and the sample does not establish a causal effect or a lasting preference.

## Cost and reproduction

The eight compact review handouts and submissions totaled 36,529, 43,841 and 43,961 Unicode characters respectively. This excludes receipts and transport framing. Across four later `memory_decisions` calls, tool contexts totaled 296, 4,310 and 4,560 characters. Compared with keeping separate results, comparisons added 120 characters across all submissions and 250 across the four later contexts. The baseline returned only the empty-result message. These counts do not estimate token usage, latency or large-backlog performance.

The [eight English and Chinese histories](held.json) came from an independent author. Both builds were frozen before opening the sample (SHA-256 `2a175e9991424c3809a3deeb92d86e6cc8cd2090d4915a4ac5294b84569ceb5b`). Each arm used four new synthetic profiles, two interleaved histories per project, one batch for choices and one for results. The [probe](probe.py) uses plugin collection, stateful MCP, loopback HTTP and embedded PostgreSQL with the same locked dependencies on WSL Linux and Python 3.12.16. All 200 baseline and 201 candidate package files matched their source inputs and resources.

Run from this checkout in the corresponding installed virtual environments with the embedded extra.

```sh
"$BASELINE/bin/python" -IB evaluations/choice_outcomes/probe.py prior
"$CANDIDATE/bin/python" -IB evaluations/choice_outcomes/probe.py separate
"$CANDIDATE/bin/python" -IB evaluations/choice_outcomes/probe.py compare
```

| Installed wheel | SHA-256 |
| --- | --- |
| #92 (`6dbcf24979667372177ff3c15b86f70dd2fc8ac7`) | `9b3e3fc05f53cf87e8ac5986d7492ae1aeab47a53781c688e6f4695f90e22e70` |
| Candidate | `94a23c4fffc730d85853d1500fd3d05c07ee85e47e3eb2ab316c812886a6144d` |
