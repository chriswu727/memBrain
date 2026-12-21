# Two weeks of integration changes on the same new histories

December 21, 2026. The full December 21 host returned all requested evidence on **109 of 128** probes, up from **73 of 128** at the December 7 cutoff. The December 21 runtime given only the same cues as the earlier build also scored **73**. This measures the evidence a host could use. There was no model answering questions or inferring links. The experiment cannot tell whether a real agent will produce these annotations or correctly use the evidence.

## Versions and controls

- **Old** is `3942c717054460638f8ae7e4d4a1dfc334cfcacc`, the last first-parent integration commit available on December 7 (dated November 21).
- **Common** and **Full** use `98ed6ca619b6785f2d4fb2a1a486d420ffaa5b84`, the December 21 tip through PR 98. Common submits only the same retrieval cues as Old. Full adds scripted annotations for relationships between experiences, an available review search on the delayed report and a decision call on two transfer probes per profile. It has more help from the host. The comparison does not isolate a single PR.
- Both wheels used the same lockfile and identical installed dependency lists on WSL2 Ubuntu, Python 3.12.16, embedded PostgreSQL 16.15, local HTTP and in-process MCP. Embeddings and activity inference were disabled. No paid inference, billing data or real profiles were used. All 181 and 203 installed payload files respectively matched their source and generated inputs. Local wheel SHA-256 digests were `8943b568a4a0ed257c6a3f880762efdaa688e8331f029605a99fd4b98b304153` and `3e2ef28f064c532759b37719352c7c5da0a62aa56773c460aa752721f7ef091f`.
- All 24 fresh installations ran serially in rotating order. The eight synthetic profiles share 16 question templates. Each triplet had identical source messages, reviewed message IDs, common cues and final user timelines. Each database held 115 event rows before the reads. The 128 probes are correlated. Do not generalize the percentages to a population or combine them with previous studies.
- See the [protocol](protocol.md), [new data](profiles.json), [scenario definitions](cases.py) and [text-free results](results.json). An unrelated smoke profile was excluded. The workloads and scoring criteria were fixed before the main run. The scoring implementation was hashed separately during the run, before inspecting formal scores. Secondary diagnostics were added to distinguish superseded history from stale current claims.

## Quality

A probe passes when all specified original strings are present without a forbidden stale value. The scorer normalizes case and whitespace. It does not award partial credit, evaluate precision or infer an answer. The table uses all available read steps.

| Evidence family | Old | Common | Full |
| --- | ---: | ---: | ---: |
| Direct facts | 16/16 | 16/16 | 16/16 |
| Ownership | 8/8 | 8/8 | 8/8 |
| Prior relationship | 8/8 | 8/8 | 8/8 |
| English question about Chinese reports | 16/16 | 16/16 | 16/16 |
| Before and after an event | 8/8 | 8/8 | 8/8 |
| Corrected original | 8/8 | 8/8 | 8/8 |
| Replaced note, strict exclusion | 0/8 | 0/8 | 0/8 |
| Use, switch and stop | 8/16 | 8/16 | 8/16 |
| Earlier benefit and later downside | 0/16 | 0/16 | 16/16 |
| Reasons and revised priority | 0/8 | 0/8 | 6/8 |
| Transfer to a new task | 1/16 | 1/16 | 15/16 |
| **All** | **73/128** | **73/128** | **109/128** |

Full gained 36 and lost zero on matched questions. Every profile gained between three and five complete results. It surfaced 260/272 required strings versus 178/272 in each other arm. On the note probes every version showed the current note and explicitly marked the old one superseded. The strict test rejects any old text. The raw field `old_note_leak` counts historical presence, not privacy incidents. Accepting marked history would add eight hits to every arm. On ownership all versions also surfaced the cousin's competing emblem. The language probes share proper names across languages. Full also benefits from host-supplied relationships. Showing all relevant material can still distract the host.

| Read scope | Old | Common | Full |
| --- | ---: | ---: | ---: |
| Session opening plus automatic injection | 69 | 69 | 90 |
| Also one common explicit search | 73 | 73 | 109 |
| Also optional decision lookup | 73 | 73 | 109 |
| First 4,096 evidence tokens of combined output | 72 | 72 | 102 |

Full added 21 hits before explicit search. The additional decision lookup alone covered 15 of 16 transfer probes but added zero complete results after common search. Combined results included material from both unrelated groups on all 16 transfer probes. The 4,096-token analysis clips evidence text in delivery order, excluding schemas and JSON framing. It is an offline sensitivity check. The Full gain falls from 36 to 30 at that cap. The full reviewer linked 16 results, confirmed seven priority corrections and could not confirm one. The cue-only runtime indexed 38 interpretations without a complete-hit improvement.

### Privacy and source controls

For each arm, all eight practice names, eight suppressed names and eight negative outcomes were visible before withdrawal and absent after a restart from the checked reads and user timeline. A retained control survived in all eight. Neither local nor server pause markers surfaced. Neither the old source revision nor the unanswered probes appeared in the checked post-run history. These are scoped read tests, not a forensic erasure or security certification.

## Cost

| o200k_base tokens | Old | Common | Full |
| --- | ---: | ---: | ---: |
| Context across 200 recorded user turns | 128,384 | 128,120 | 130,322 |
| Two reviews per profile, both directions | 13,166 | 29,065 | 34,224 |
| Note payloads | 2,391 | 2,405 | 2,397 |
| All 128 read probes | 410,294 | 410,035 | 428,822 |
| **Combined measured traffic** | **554,235** | **569,625** | **595,765** |
| Mean per read probe | 3,205 | 3,203 | 3,350 |
| Separate catalog per full listing | 3,241 | 4,252 | 4,252 |

Full used 7.49% more measured tokens than Old, 4.52% more per probe and 2.60 times as much review traffic. The catalog grew 31.2% and is excluded from the total because host delivery and caching are unknown. The total divided by strict hits fell from 7,592 to 5,466 tokens in this workload. This ratio depends on the mix of questions and review frequency. Each probe pays a new opening. Openings alone consumed 256,064 tokens in Full. The tool catalog is a normalized listing. Other costs use actual context strings and compact serialized arguments and results, with note payloads counted at the SDK boundary. No inference, prompt-cache or developer subscription charges can be derived from this meter.

| Serial latency, median / p95 in ms | n per arm | Old | Common | Full |
| --- | ---: | ---: | ---: | ---: |
| Initial service start | 8 | 20,261 / 21,049 | 19,903 / 20,274 | 19,947 / 20,643 |
| Reopen populated database | 8 | 2,768 / 3,053 | 2,681 / 2,917 | 2,786 / 2,925 |
| First probe after restart | 8 | 785 / 914 | 821 / 860 | 844 / 950 |
| Later probes, new sessions | 120 | 669 / 1,044 | 641 / 965 | 673 / 1,019 |
| Later automatic prompt hook | 120 | 299 / 596 | 282 / 588 | 297 / 597 |
| Later deliberate search | 120 | 91 / 260 | 84 / 232 | 91 / 243 |
| Review round | 16 | 47 / 83 | 58 / 83 | 86 / 157 |
| Finish a recorded turn | 200 | 241 / 304 | 235 / 275 | 242 / 302 |

Later probes include opening, injection, search and any decision read. The Full median rose by about 4 ms. Extra decision calls took a median 26.75 ms on 16 probes. Review latency increased appreciably. Startup excludes wheel installation. Small samples make p95 for eight runs the maximum. These same-machine observations do not establish a speedup.

| Mean database space per profile, KiB | Old | Common | Full |
| --- | ---: | ---: | ---: |
| Initial allocated | 1,040 | 1,112 | 1,112 |
| Live row growth | 1,392.22 | 1,394.97 | 1,397.22 |
| Allocated growth | 2,749 | 2,813 | 2,854 |
| Of which index growth | 690 | 715 | 757 |
| Loaded allocated | 3,789 | 3,925 | 3,966 |

Full added about 5 KiB of live data and 105 KiB of allocation during ingestion compared with Old. Another 72 KiB was already allocated at initialization. Index growth accounts for 67 KiB of the additional 105 KiB. Live bytes sum PostgreSQL row sizes. Allocation sums public table relations including indexes and TOAST. Page granularity, initialization and small profiles preclude extrapolating a long-term per-user price.

## Reproduction

From a checkout containing both commits run `bash evaluations/two_week_comparison/compare.sh` with uv, Python 3.12 and the embedded database dependencies available. The separate meter uses tiktoken 0.14.0 and needs the o200k_base vocabulary. The runner prints its temporary directory. Keep the text-free summary, then remove that run's scratch directory after its services stop. IDs, timing and page allocation can vary. In paired keys the three binary digits correspond to Old, Common and Full. Latency arrays contain sample count, median and nearest-rank p95 in milliseconds. No product runtime change is part of this report.
