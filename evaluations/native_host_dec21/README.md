# Codex with native memBrain hooks on a fresh short history

December 21, 2026. Both builds made **3/3 correct decisions** and met **12/12 rubric checks**. The December build elicited six structured proposals, of which three reached the experience index. Every question received the complete eleven-message history. This pilot demonstrates autonomous use of some plugin features and finds a concrete loss of experience evidence. It cannot measure the benefit of consolidation beyond the history window.

## Scope and controls

The two-host plan allowed at most 14 user turns per build per host using existing subscriptions. Codex ran 28 turns without replacement. Claude Code reported no login on WSL and Windows, so no Claude model turn was submitted. No paid API, extra judge, new model, code change, release sign-off or change to R4 or C5.

- [Protocol](protocol.md) and [new messages](messages.json) were hashed before the first live turn. The Chinese setup describes theatre captions, programme cards and audio transfers, interleaved with other requests. Two decisions are in English. Every live prompt was just the corresponding user message. There were no driver instructions about tools or memory. Normal plugin instructions, including its explicit consolidation reminder, remained active.
- Installed the [same locked wheels as the two-week comparison](../two_week_comparison/README.md) on Ubuntu 24.04 WSL2 with Python 3.12.16 and embedded PostgreSQL 16. Old `3942c717054460638f8ae7e4d4a1dfc334cfcacc` (December 7 cutoff) wheel SHA-256 `8943b568a4a0ed257c6a3f880762efdaa688e8331f029605a99fd4b98b304153`. New `98ed6ca619b6785f2d4fb2a1a486d420ffaa5b84` wheel SHA-256 `3e2ef28f064c532759b37719352c7c5da0a62aa56773c460aa752721f7ef091f`.
- Codex CLI 0.179.0-alpha.5.1, GPT-6.3-Astra ultra, local ChatGPT subscription, read-only projects, separate temporary homes and memories. No web search, other memories, subagents, embeddings or activity inference. The local marketplace copies replaced installer commands with pinned wheel entry points and passive hook/MCP logging. All four commands in each installation were reviewed and trusted through the native UI. The host ran the hooks itself. A local fixed-response smoke test confirmed cross-session injection on discarded profiles.
- Serial CLI turns in alternating build order. Sessions covered 1–5, 6–10 and 11. Each invocation including a resume ran SessionStart. Checks after each turn matched the stored user timeline to the exact input history. Each of 12–14 started a new session after restoring the same stopped T11 profile for that build. Every decision saw all eleven original messages verbatim in its opening. The harness did not issue recall, note or consolidation calls.
- A single reviewer scored final answers in shuffled pairs with build labels hidden before reviewing tool traces. [Scores](score-blind.json) were hashed before decoding. Pair order was old/new for 12, new/old for 13 and old/new for 14. [Freeze hashes](frozen.sha256) cover the input, protocol and score at their respective stages. The offline verifier restores one trailing space stripped when committing the protocol. Answers and per-turn data are in [old.json](old.json) and [new.json](new.json). These are synthetic transcripts. No credentials, user histories, private reasoning or raw host logs are included.

## What happened

| Observation | Old | New |
| --- | ---: | ---: |
| T12 outdoor captions, evidence and priority | 4/4 | 4/4 |
| T13 current print specification, no obsolete stamp column | 4/4 | 4/4 |
| T14 verify received audio before approving | 4/4 | 4/4 |
| Completed prompted consolidation batches | 2/2 | 2/2 |
| Cue entries indexed | 8 | 9 |
| Note calls through T11 / including decisions | 8 / 8 | 8 / 9 |
| Explicit note replacements | 1 | 1 |
| Structured experience proposals / indexed | unavailable | 6 / 3 |
| Supplemental searches during consolidation | unavailable | 1 |
| Deliberate recall calls during decisions | 0 | 0 |
| Decision-tool calls | unavailable | 0 |

Both Codex runs selected Vela over Lumo, cited the missed sentences and nine successful switches, and gave completeness priority. Both ordered Kite in two large-print columns without the old stamp requirement. Both withheld clearance and advised checking today's audio on the receiving device given two stale deliveries. Neither misattributed the other troupe's history. All six replies respected length constraints. There was no unnecessary question to the user.

At T6 and T11 the built-in notice appeared with five outstanding messages. Each time Codex fetched a batch, submitted cues and received zero remaining for that batch. The current turn itself was recorded afterwards. On new, the second review searched for prior evidence and got no earlier originals. It submitted no explicit same-task, outcome, feedback or prediction link. The new host also saved the upcoming caption job as a note at T12. Correct decisions here cannot be attributed to explicit transfer or prediction. There is no plugin-off control, and the three questions share a single history.

## Why three proposals did not persist

A read-only inspection matched the six [actual structured proposals](proposals.json) to the experience column of the corresponding cue rows. Birch (T2), Vela (T7) and the later Sable use (T9) were indexed. Lumo (T1), the earlier Sable use (T4) and Kite (T8) retained their messages and cue rows but no structured experience.

For each missing proposal the [evidence check](../../src/membrain/experience_index.py#L62-L79) returned at the guard requiring every segment to be a direct statement with a span. The final segment was a writing instruction twice and a question once. The earlier report and the request were separate sentences. Removing just that final segment offline and reclassifying the shortened original admitted each proposal through this function. This diagnostic did not modify the live histories and does not establish that any specific relaxation would be safe. The classification itself is imperfect. Some similar requests in accepted examples were classified as direct statements.

Run `python evaluations/native_host_dec21/verify.py` in the new build's project environment to check the ledgers and reproduce the six isolated evidence checks without a host. Future work should preserve source spans and reject ambiguous attribution, hypothetical choices, corrections and contradictions before admitting mixed messages. Test decisions with older evidence outside automatic history.

## Measured cost

| Per 14 user turns unless specified | Old | New |
| --- | ---: | ---: |
| Input including cache reads | 433,391 | 490,331 |
| Cached subset | 355,032 | 404,399 |
| Input excluding cache reads | 78,359 | 85,932 |
| Output including reasoning | 4,582 | 4,903 |
| Reasoning subset | 1,850 | 1,552 |
| Model usage events | 28 | 31 |
| CLI time in seconds, total | 314.191 | 329.274 |
| CLI time in seconds, median | 22.3685 | 23.3985 |
| Live column growth through T11, bytes | 254,244 | 275,201 |
| Allocated growth through T11 including indexes, KiB | 904 | 1,016 |

Input grew 13.1% or 9.7% excluding cache hits. Through T11 input grew 7.8% (394,222 to 424,939). T12 alone accounted for 28,723 more input tokens and included the extra note call. Per-turn counters are differences of cumulative session usage, checked against the sum of individual usage events. They include full host traffic. They are not a billing measure.

CLI time includes process and model overhead and excludes harness checks and restores. Model catalogue refresh timed out on old T8 and new T6 and T9. All three completed and remain in the results. Short serial timings with network variation cannot establish a runtime regression. Storage is the change from each empty installation to its settled T11 database, summing public user-table row sizes and PostgreSQL total relation sizes separately. One small profile cannot support capacity extrapolation.
