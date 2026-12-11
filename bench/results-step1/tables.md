| Kind | n | memBrain 1,000 | baseline 1,000 |
| --- | ---: | ---: | ---: |
| update | 15 | 86.7% (86.7-86.7) | 100.0% (100.0-100.0) |
| time | 15 | 66.7% (66.7-66.7) | 66.7% (66.7-66.7) |
| multi-session | 15 | 66.7% (66.7-66.7) | 53.3% (53.3-53.3) |
| who-said-it | 15 | 46.7% (46.7-46.7) | 86.7% (86.7-86.7) |
| who-said-it (dataset) | 8 | 25.0% (25.0-25.0) | 100.0% (100.0-100.0) |
| who-said-it (authored) | 7 | 71.4% (71.4-71.4) | 71.4% (71.4-71.4) |
| all | 60 | 66.7% (66.7-66.7) | 76.7% (76.7-76.7) |

| Size | hook p50 ms | hook p95 ms | recall p50 ms | recall p95 ms | baseline p50 / p95 ms | searchable p50 ms | searchable p95 ms | indexed p95 ms |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000 | 2263 (2205-2351) | 2531 (2446-2584) | 220 (209-226) | 283 (269-303) | 5 (5-5) / 7 (6-7) | 279 (278-280) | 686 (354-1322) | 1382 (1302-1526) |

Not clean: 10,000 distractors stored, indexing unfinished (66,361 embedding jobs pending before the pass, 54,841 after); one pass.

- update: memBrain 73.3%, baseline 80.0%
- time: memBrain 60.0%, baseline 46.7%
- multi-session: memBrain 40.0%, baseline 33.3%
- who-said-it: memBrain 46.7%, baseline 80.0%
- who-said-it (dataset): memBrain 25.0%, baseline 100.0%
- who-said-it (authored): memBrain 71.4%, baseline 57.1%
- all: memBrain 55.0%, baseline 60.0%
- prompt_ms: p50 4162 ms, p95 4521 ms
- recall_ms: p50 916 ms, p95 1055 ms
- baseline_ms: p50 7 ms, p95 9 ms
