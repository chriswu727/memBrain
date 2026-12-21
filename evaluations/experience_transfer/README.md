# Can a host transfer an experience when the language and task change?

A host that supplied a paraphrase could assemble both choices and the earlier outcome in 10 of 12 new scenarios. Repeating the new message verbatim on the same search path gave 1 of 12. This checks the plugin's ability to use a host's interpretation. A script supplied the phrases and the final decisions. No real agent was scored.

## Installed results

| What the review made available | [#94](https://github.com/chriswu727/memBrain/pull/94) | New first page | First page + literal search | First page + paraphrases |
| --- | ---: | ---: | ---: | ---: |
| Both choices and exact prior result | 1/12 | 1/12 | 1/12 | 10/12 |
| Same measure when result languages differ | 0/11 | 0/11 | 0/11 | 9/11 |

After scoring availability, a scripted judge proposed only the intended pairs with both choices and the exact older result present. The baseline confirmed 1 pair and returned all four source texts in decision context for that pair. The new flow confirmed 10 pairs and returned all four texts for each. The recent choice alone was available in 8/12 baseline and 12/12 supplemented reviews. Finding a choice does not imply the plugin can transfer its consequences.

- Only case 9, a partner's sleep, worked on every path. Paraphrases also recovered cases 0, 1, 3, 4, 5, 6, 7, 8 and 11. For example, a Spanish report about fan noise led back to an English report about a heater spoiling audio. The same issue can have opposite results, as with removing wall fixtures.
- Cases 2 and 10 missed the earlier evidence. Cold label legibility and rain-smudged addresses used different descriptions. English search terms for a camera strap did not reach a Chinese report about marks from a violin rest. An English paraphrase is no universal bridge.
- Six unrelated control batches produced 24 initial candidates per version and zero additional candidates on the new search. Several terms already matched older reports. No control text appeared in decision context after empty submissions. On the target batches, 16 supplemental candidates yielded 13 newly available intended originals (4 recent and 9 older). Three additional candidates were outside the intended pairs. A real agent could misinterpret these. A scripted judge that knows the pairs cannot measure false association rates.

## Cost

| WSL2 warm review | Median ms | p95 ms | Six response sets, characters |
| --- | ---: | ---: | ---: |
| #94 | 24.38 | 36.51 | 31,972 |
| New initial page | 25.01 | 35.05 | 34,540 |
| New initial page plus optional paraphrase lookup | 50.27 | 66.91 | 38,245 |

The instructions increased initial characters by 8.0%. Always searching increased response characters by 19.6% over #94, plus 1,072 characters of search requests across six batches. Compact Unicode JSON counts exclude protocol framing and are not token counts. One optional lookup costs a second round trip. The warm path includes MCP dispatch, local HTTP and PostgreSQL, excluding startup, saving, host reasoning and full chat latency. Six serial repeats per profile gave 36 observations per path, with nearest-rank p95. Repeats used fresh handouts and checked equality. The baseline ran first. This small run supports no speed claim.

## Protocol and limits

Both wheels used Python 3.12.16 and identical locked dependencies. The discovery implementation and wheels were frozen before the fixtures. [Current reports and search phrases](current.json) were written before the [older histories](past.json). The implementer authored both, so this is not independent blind evidence. The 12 reports span Chinese, English, Spanish, Japanese, German, French and Korean. All search sets here are English. Choice capture uses a regular English sentence template. This does not measure unconstrained choice extraction or automatic language selection.

Each arm used six disposable embedded PostgreSQL profiles with two cases per profile. The [probe](probe.py) seeds six older choices with outcomes, including four decoys, then two more choices with six distractors. Six reports continue a previous conversation and six start a different one. The stateful MCP tool receives two reports plus three fillers. It receives only the new IDs and phrases during search. No prior IDs or intended links are sent before scoring. A hit anywhere on the shared page counts. The literal control gets its own handout. The final submission uses the [scripted result labels](judgments.json) and exact original IDs from the available evidence. Controls use five unrelated messages and search the first four. No background inference or subscription tests were used.

Run the same checkout and working directory with each wheel installed separately in a locked environment with the embedded extra and a task-owned temporary root.

```sh
"$VIRTUAL_ENV/bin/python" -IB evaluations/experience_transfer/probe.py
```

Sum task flags separately from group counts. Pool warm samples by path. Only the new arm performs searches. The baseline's literal field repeats its initial availability. The probe stops each temporary service.

| Artifact | SHA-256 |
| --- | --- |
| #94 wheel at `cd7731ee3f187aa4d9fbc427cedfcb016852fac3` | `0cfb0807c9f1335b83ac62363db86de903606e8a33f63b5091f68368bcfe8389` |
| Host search wheel | `316be13310c5e2eb3f5deb8a51b672875861bb79527276329b1c407621614c8e` |
| Current reports and phrases | `a688a19372e5efae43f9b0d050e2f8d402517c9336ae2a1623494f65f2fb420d` |
| Older histories | `4a2ddd2d89e7e14fdd7c33ea1a277d13739a7b4072398689bd8e9d5f5f6abf4d` |
