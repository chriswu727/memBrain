# Learning when a past result applies

A scripted host chose a smaller lossless encoding on **66 of 108** fresh packets with conditional evidence, compared with **54** using the previous aggregate hint and **60** using the previous originals plus known aliases. With equally complete sources, the stronger reader matched the new result. This tests an executed choice and its byte cost. There was no live agent inference or general intelligence evaluation.

## Decision comparison

The host chooses whether to transpose a fixed-width byte matrix before compressing it. Decisions use previous user reports. The next payload is generated only after the selection, and both layouts are actually compressed with zlib and decompressed to verify the encoded bytes. Lower byte count wins. Both layouts are lossless and the same shape is known to the reader. This measures compressed payload size only. It excludes CPU, metadata and any cost of transferring memory context.

| Reader and memory | Choices with directional advice | Smaller layout | Total bytes |
| --- | ---: | ---: | ---: |
| Always keep rows | 0 | 54/108 | 840,818 |
| #95 aggregate hint | 0 | 54/108 | 840,818 |
| #95 originals and known aliases | 12 | 60/108 | 834,996 |
| First conditional advice frozen across later phases | 36 | 48/108 | 846,820 |
| Revised conditional advice | 24 | 66/108 | 829,215 |
| Revised originals and known aliases | 24 | 66/108 | 829,215 |

- A single fixed reader uses an applicable recurring benefit to choose columns and a recurring cost to keep rows. On these histories the previous hint was mixed or missing, so the reader used the same default as any other abstention, keeping rows. A four-row compression pilot instead of that default gave 53/108 on #95 and 65/108 on the revised build.
- The stronger raw reader knows both names for each setting and uses the outcome lines and choice numbers, requiring two distinct choices and no opposing result. With the same complete evidence in the first 72 decisions, it matched conditional advice at 42/72 on both builds. The remaining six wins over this control come from preserving a nine-source history that #95 withheld. A capable host already able to reconstruct the conditions may see little gain on short histories.
- Of 36 decisions for completely new streams, both builds fell back every time and got 18 right. The 108 packets come from four profiles, three phases, three streams and three draws per stream. They are correlated observations, far fewer than 108 independent reasoning tasks. No statistical significance is claimed.

## Counterexamples and recovery

The first stream alone changed after two independent choices. The host then reported a contrary result on an old choice. Across the next 24 packets in that stream, unconditional reuse of the first advice got 0/24 right. Suspending it gave 12/24 through the default. A post-hoc stress test kept these decisions but generated 24 new packets from the original distribution, modeling a one-off exception. Frozen advice won 24/24 there and suspension still gave 12/24. One contradictory observation cannot distinguish a permanent shift from a one-off event.

After seeing this limitation we added a cautious way to resume learning. Two independent trials **made after** the first conflict and the latest opposing observation may support a tentative direction. A delayed update to an old trial cannot do so. The counterexample stays visible. The original 108 decisions were identical after this change.

A separate [follow-up](followup.py) used four fresh histories with two recoveries and two reversals, all with two new trials after the contradiction. Each history had six unseen packets per stress condition. Both builds saw all sources. The scripted reader follows the recent direction when offered.

| Next six packets per history | Keep advice suspended | Tentative new direction |
| --- | ---: | ---: |
| Latest behavior persists | 12/24, 186,623 bytes | 24/24, 174,587 bytes |
| Every stream flips again without warning | 12/24, 185,919 bytes | 0/24, 197,709 bytes |

The extremes are intentional. Pooled equally, both strategies won 24/48. Past experience cannot predict an unobserved reversal. Check current evidence when conditions may have changed, especially for consequential decisions. The script deliberately acted on the guidance without asking for new information.

## Protocol and costs

- [Fixtures](fixtures.json), [workload and decision policy](workload.py), [installed MCP probe](probe.py) and [scorer](score.py). The implementation was frozen before the initial fixtures. The follow-up was designed after seeing the initial results, then used new histories and seeds after the revised wheel was frozen. These are developer-authored synthetic traces and scripted host interpretations, including aliases and explicit scope links. The runtime has no knowledge of these encodings, templates or score.
- Each profile has two observed settings and one unfamiliar stream. In phase one the host reports three choices and their measured effects. Phase two adds a counterexample for the first choice. Phase three adds another independent choice and result in the other setting. Tool connections are recreated between capture and decision. The same new messages and outcome polarities go to both versions. Only a host offered condition support sends condition annotations. The service checks spans, scope and history. The host judges semantics.
- WSL2, Python 3.12.16, identical locked dependencies, embedded PostgreSQL, loopback HTTP, in-process MCP and serial reads. Median / nearest-rank p95 of 60 warm decision reads per arm were 18.09 / 29.25 ms on #95 and 16.99 / 26.55 ms on the revised build. The initial read, start, writes, compression and host reasoning were excluded. The small sequential sample and different output coverage support no speed claim.
- Across 12 decision contexts the previous build returned 7,897 characters with eight complete histories. The revised build returned 15,086 with all twelve histories. On the eight common pages alone the totals were 7,601 and 9,446 characters. These are Unicode characters, not tokens. The 2,200-character decision budget still applies to each page. Missing or oversized groups are withheld whole.

## Reproduction

In the same checkout, activate each wheel environment with the locked embedded extra. Use a disposable temporary root and the same working directory. Replace the output filename per run. For the first comparison use #95 and the revised wheel. For the follow-up use the suspension and revised wheels. The scripts start and stop isolated profiles.

```sh
"$VIRTUAL_ENV/bin/python" -IB evaluations/conditional_outcomes/probe.py > arm.jsonl
"$VIRTUAL_ENV/bin/python" -IB evaluations/conditional_outcomes/score.py prior.jsonl revised.jsonl
"$VIRTUAL_ENV/bin/python" -IB evaluations/conditional_outcomes/followup.py > followup-arm.jsonl
```

Group follow-up rows by `stress`, sum `correct` and add `sizes[choice or 0]`. Compare identical seeds and paired layout sizes between arms.

| Wheel | SHA-256 |
| --- | --- |
| [#95](https://github.com/chriswu727/memBrain/pull/95) | `316be13310c5e2eb3f5deb8a51b672875861bb79527276329b1c407621614c8e` |
| Suspension at `58811f480017f2eee958b8c45aee83b968ef9260` | `5785f2ad1d755e6d4b177733d5841aa8c7d2b80f3faabd8edc80a17605406301` |
| Revised guidance | `90b2857a9645c68a83d38230f0b9cb7e5ba9961e4fef1f15e8ce21c01aebe43c` |
