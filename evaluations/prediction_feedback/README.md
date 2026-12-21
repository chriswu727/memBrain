# Learning from the outcome of a prediction

## What changed

The old installed plugin already accepted new outcomes after each choice, suspended disputed guidance and could check current measurements. It had no attribution of a prediction to a later outcome. The candidate can use that attribution to reopen an assumption, distinguish a failed pilot from an observed result and resume using a direction after independent evidence. Both arms receive the same complete outcome history after every step.

## Method

We froze runtime sources before creating the streams. This is a scripted host study with real executions. It tests which decisions follow from the tools when the host provides a valid chronology and appropriate semantic links. No model chose to use a tool, assessed similarity, wrote a report or chose a measurement. No paid or subscription tests ran.

- Each installed wheel ran with the same locked embedded dependencies under Python 3.12.16 in WSL Ubuntu. Each of 20 independent profiles used an isolated PostgreSQL database, a local service, host turn capture and in-process MCP tool calls over a real HTTP client. The original installation was built from integration commit `590bb5a0ed31011c6c0717cc8ce4cabbec2e1a5a`. The two wheels matched source plus generated package inputs (202 and 203 files respectively).
- Each profile starts with two independent choices and their observed effects. Six further choices follow, always with the same declared setting, routine stakes and a reported match. Only the new arm supplies the current recording capture to request a prospective token. Both use a fresh MCP server per decision, retaining the connection through that decision's outcome review. Confirmed feedback must survive the next reconnect.
- The task is selecting the lowest five percent of distinct integer keys, rounded down. Compare full sorting to a heap selection on the identical input. We count less-than comparisons, checking that the outputs match. The hidden variable is input order. One regime is sorted and the other is shuffled. Each stream runs from both starting regimes. In [streams.json](streams.json), the first binary string gives target regimes, the second gives pilot regimes, and one denotes a switch from the starting regime. Only the generator sees the schedules. Sorted cases intentionally repeat a deterministic order. Shuffled inputs have independent seeds.
- A request to verify triggers two small comparisons (96 and 128 keys) with zero margin. No new direct target check is available before choosing. When the plugin gives no direction the host falls back to sorting. The held-out target (2,048 keys) is executed **after** the decision under both strategies and fully reported, including when the preferred action was sorting. The simulated user has therefore used the heap in every comparison and can report its actual effect. Unused pilots are generated for the always-check control after the decision.
- The installed plugin validates quotes, links and chronology. The scripted reviewer supplies the semantic equivalences, the same-effect and same-setting links, and the actual result, including any downside. It never labels the predicted direction as the result. The generator does not share the next target or its outcome with the decision code. This favorable full-feedback assumption can fail in real use where only the chosen action is observable.
- Controls include always sorting, always taking the heap, repeating the last measured winner and always checking. The pilot policy chooses the heap only when it wins both trials. Correctness counts the cheaper target choice including defaults. The score charges both algorithms on both pilots whenever requested. We report the cost of the selected action plus pilots and separately the cost of executing both target strategies to obtain feedback plus pilots. These are comparison counts. They exclude setup, storage, tool latency, history creation and any model cost.

## Sequential results

| Policy | Correct / 120 | Checks | Selected comparisons | Pilot comparisons | Selected + pilots | Both targets + pilots |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Sort | 60 | 0 | 1,314,580 | 0 | 1,314,580 | 1,770,425 |
| Heap | 60 | 0 | 455,845 | 0 | 455,845 | 1,770,425 |
| Last winner | 88 | 0 | 668,588 | 0 | 668,588 | 1,770,425 |
| Always check | 88 | 120 | 668,828 | 121,536 | 790,364 | 1,891,961 |
| Prior | 80 | 80 | 730,691 | 81,122 | 811,813 | 1,851,547 |
| With predictions | 90 | 50 | 652,721 | 50,811 | 703,532 | 1,821,236 |

The candidate linked all 120 forecasts. It improved ten choices and lost none relative to the prior. All ten gains came from two patterns of pilot failure (six in stale samples and four in unrelated samples, across both orientations). In 20 decisions following independently confirmed recovery, it skipped the pilot and matched the prior's 18 correct choices. There was no improvement on the first three decisions of each stream. In particular the candidate cannot anticipate an unseen switch before observing any evidence.

The candidate used 37.5% fewer verification rounds. Selected work plus checks fell 13.3%, while the actual double-run feedback protocol saved 1.6%. The last-winner control was cheaper for just two fewer correct decisions. Always selecting the heap was cheaper still because the penalties are asymmetric. Maximizing the number of correct decisions does not minimize total work.

Median first decision time after initialization was 35.53 ms on the prior and 34.07 ms on the candidate (20 profiles per arm). Subsequent medians were 50.86 and 47.71 ms (100 per arm). This includes the MCP decision calls and any pilots, excluding prompt creation, target measurements and review. The candidate used 290 decision calls versus 320, with median compact initial response size growing from 1,641 to 1,762.5 characters. Runs were sequential on one machine. These timings do not establish a general speed improvement.

## Randomized transfer and missing feedback

After the first comparison, we kept the same frozen wheels and created [a second experiment](stress.py). This one directly exercises the installed lesson and check logic with synthetic already-verified inputs. It bypasses host tools, receipt validation and storage. The objective is encoded size for a set of IDs, using a bitmap or an array of unsigned 16-bit integers. Both representations must reconstruct the same set. The target universe has 2,040 IDs. Each pilot compares both encodings on 104 and 152 possible IDs. We charge output bytes for each comparison. There is no charge for the unselected target encoding on steps without feedback.

Each cell uses 256 seeded streams of six decisions. Cells reuse seeds to compare switch probabilities and feedback coverage, so the pooled numbers describe 6,144 decisions, not independent samples. At each step the hidden density regime switches with probability 0.18 or 0.45. Both pilots share a regime which differs from the current one with probability 0.22. The host only learns outcomes selected for feedback. Missing feedback does not count as success.

| Switch probability | Feedback probability | Prior correct | New correct | Prior checks | New checks | Prior charged bytes | New charged bytes |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| .18 | 1 | 1,232 | 1,245 | 539 | 425 | 375,192 | 366,617 |
| .18 | .5 | 1,171 | 1,172 | 376 | 350 | 373,411 | 371,746 |
| .45 | 1 | 1,037 | 1,014 | 980 | 815 | 430,335 | 423,060 |
| .45 | .5 | 963 | 960 | 682 | 638 | 422,983 | 420,500 |

Accuracy slipped from 4,403/6,144 (71.66%) to 4,391/6,144 (71.47%). Checking fell from 2,577 to 2,228 rounds. The chosen outputs alone grew from 1,429,675 to 1,433,103 bytes. Lower pilot volume reduced the combined cost by 1.25%. Including the other target on the 4,608 audited steps, volume fell from 2,981,368 to 2,958,433 bytes. Repeating the last observed winner got 4,163 correct without any pilots. Frequent switches remain a failure mode. These comparisons do not demonstrate an across-the-board increase in accuracy or autonomous behavior by a real model.

## Reproduction

Build the wheels separately using the locked embedded dependencies and activate each environment in turn. Run both from the candidate evaluation tree in a labelled working directory, with a task-owned scratch directory. Do not use real profiles. The scripts use temporary synthetic data.

```sh
p=evaluations/prediction_feedback
# Prior installation
python -IB "$p/probe.py" > "$scratch/prior.jsonl"
python -IB "$p/stress.py"
# Candidate installation
python -IB "$p/probe.py" --track > "$scratch/candidate.jsonl"
python -IB "$p/stress.py" --track
python -IB "$p/score.py" "$scratch/prior.jsonl" "$scratch/candidate.jsonl"
```

The local SHA-256 wheel digests were `42420d967dcd2fa902c64871597f99883fda935d61f0f3c64349d3947979ae74` (prior) and `3e2ef28f064c532759b37719352c7c5da0a62aa56773c460aa752721f7ef091f` (candidate). A separate multi-example regression initially failed because prediction issuance used the last example on the page. After binding to the selected example, we reran both candidate experiments. All choices, links and cost counts matched the first run. Timings here use the corrected build. No platform, release or real-model qualification is implied.
