# Evidence for an unfamiliar decision

A user can care about maintainability when choosing a keyboard and building shelves, then ask which espresso machine to buy. A host might check spare parts and ease of repair when two options otherwise fit. If the user explicitly wants the cheapest sealed unit, that requirement decides the recommendation. That is an illustration of intended behavior. This comparison measures the evidence reaching the host, without generating or grading answers.

## Results

Eight new recommendation questions covered four pairs of unrelated decision histories. Both installed wheels indexed all 20 reports and reconstructed all eight criteria from the original IDs. Each example below counts only when **every** relevant user report is available, including challenges and exceptions.

| On eight open questions | #90 | Candidate |
| --- | ---: | ---: |
| Complete evidence from opening, automatic recall and deliberate search combined | 0 | 0 |
| Complete evidence with the additional tool when available | 0 | 8 |
| Additional tool also returned the other history in the project | N/A | 8 |
| Extra response characters | 0 | 9,170 |

The added tool made two mixed groups and two one-off exceptions visible alongside four recurring groups. Each pair of questions used the same project, so both questions received the same two groups. This is a shortlist ordered by recency. It does not rank by semantic relevance. Each call added 785–1,465 characters (mean 1,146) including the competing example. The server instructions grew by 165 characters per initialization, excluding tool schemas. Counts are Unicode characters. No latency or token-cost claim is made.

In four fresh deletion checks on the candidate, removing one decision from the first group withdrew that entire example and kept the second intact in 4/4 cases. The probe used the same live MCP server before and after removal.

For the eight variants with explicit overriding requirements, the script skipped the new tool. Ordinary recall still returned complete earlier evidence on two variants and partial evidence on two more in both arms. Respecting the user's current constraint remains the host's job. The test cannot show whether a real agent will choose the right tool, ignore a distractor, honor an override or recommend better options.

## Method and limits

A separate author prepared [the fixture](blind.json) before the runtime freeze. Its original SHA-256 was `02bdfdb24c975299c113b600374c1a26ac50cb225ce2cb9b192fc178e7b854be`. The implementation did not inspect the contents until after both builds were frozen. The checked-in JSON preserves the data with normalized formatting. Each report supplies the original, purpose, action, choice, mode, cue, exact reason and stance. The English and Chinese cases include cross-language histories. The ground-truth tradeoff descriptions are never passed to the runtime.

The [probe](probe.py) uses the same scripted annotations on both versions, with two histories per synthetic brain. After review, 42 unrelated arithmetic requests fill the normal opening history. We call session start, prompt recall and `memory_recall` with the new question as written. This tests a cold topic with no prior keywords supplied. A different host might try better search terms. On open questions missing evidence, a script calls `memory_decisions()` once if offered. It passes no task, project, ID or retrieval cue. No model or subscription evaluation ran.

The service considers 64 recently indexed decision reports across the brain before checking the exact workspace label, actor and branch. It verifies up to eight groups, returns up to three and the plugin includes only complete groups within 2,200 characters. Long groups can leave no usable example. Workspace labels can coincide across directories. This small sample does not measure coverage on a large personal history.

## Reproduction

Run the same probe in the repository with each installed `[embedded]` wheel in an active virtual environment. WSL Linux, Python 3.12.16, identical locked dependencies, loopback HTTP, embedded PostgreSQL, stateful MCP and default budgets. All 198 baseline and 200 candidate files under the packaged `membrain` directory matched the source inputs and packaged resources.

```sh
"$VIRTUAL_ENV/bin/python" -IB evaluations/transfer/probe.py
```

| Installed wheel | SHA-256 |
| --- | --- |
| #90 (`397fe898432b07a1a424182df55b16e9f6a0c5c1`) | `faa1e124009d140c133c7e10893b1c011d9b8ba4311949ffab68b499209db875` |
| Candidate | `f6d90a39c21afe9d2332847aadcfb5ebd5fc988070d34412f3bc43fd05009b89` |
