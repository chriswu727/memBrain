# When should the host check a past result?

This is a scripted host comparison with real measured outcomes. It tests the decisions a host can make using the installed plugin. No language model interpreted a message, volunteered a check, chose a metric or assessed risk here. No paid or subscription tests ran.

## Protocol

The baseline was integration commit `e340bb90f8266821ab65b390b21547848b059da0`. The candidate added confidence, a current fit check and optional paired observations. The first query workload exposed a regression. We kept it, added a different query with a fresh seed, then added an optional environmental reading after seeing the failure on biased samples. The last workload uses a new domain and new samples after that change. We repeated both query workloads on the final wheel without supplying the optional reading. This is sequential development evidence, not a blinded benchmark.

Each arm used its own installed wheel, locked embedded dependencies, a local service and a fresh PostgreSQL profile per history on WSL Ubuntu. The harness recorded earlier choices and measured effects through host turns, linked choices and conditions using `memory_consolidate`, and called `memory_decisions` via the MCP server in process. The service calls used loopback HTTP. A script supplied the host judgments. The plugin had no access to the workload generator or the next outcome. We determined the plan before executing both options on the held-out input and required equal answers or lossless reconstruction.

Each workload has eight histories and twelve decisions per history. The +/- symbols generate historical workloads, not claims of benefit or harm. Claims use measured results. Each new case has a reported fit and a three-character pattern for two pilots and one unseen target. An equals sign keeps the reference regime and an exclamation mark flips it. The reference is the second historical regime when present, otherwise the first. Each input has its own seed. No case learns from another target. None of these 96-case sets represents 96 independent users.

- **Sum** and **ordered** compare a full scan with a forced non-covering index on an in-memory SQLite table. Both read values under a key cutoff. Ordered also returns them in insertion order. The metric is SQLite 3.53.1 VM progress callbacks at interval one, not elapsed time or database I/O. Each history input has 512 rows. Pilots have 64 and 96 rows and the target has 3,072.
- **Sensor** compares bit packing with run-length encoding on simulated binary samples. Each history uses 2,048 bits, pilots use 512 and 768, and targets use 16,384. We count encoded bytes. Sampling intervals are available before encoding. The simulator makes changes more likely over longer intervals, except on hidden-noise targets. A five-millisecond tolerance separates the two simulated cadences. Interval information is strongly predictive by construction. No runtime code knows which cadence favors which encoding.

All choices are routine. Without a direction the host defaults to the baseline, a scan or bit packing. The old history policy follows recurring or recently recovered advice without measuring. Signal checks only changed or unknown fit. Always pays for both pilots on every task. The text policy reads the old recurring guidance and independently implements the same comparison for all other histories or non-matches. It gets no interval readings. In these controls the option must beat the baseline by more than ten units on both pilots to displace the fallback. The plugin asks for a plan, then supplies paired measurements only on `verify`. Its measured-condition variant also supplies previous, current and pilot intervals. No policy sees the target result before choosing.

The score counts a decision as correct when its choice costs less on the target. The charged total adds both alternatives on both pilots whenever the policy examined them. Counterfactual executions used only to score policies are excluded. Charged bytes represent output volume if pilot outputs were also charged. Neither metric includes host time, memory calls, setup or historical measurements. The harness generates unused pilots after the choice solely for control scoring.

## Results

Each cell gives correct choices out of 96, the number of two-pilot checks and the charged total. Compare columns only within a workload.

| Policy | Sum (VM steps) | Ordered (VM steps) | Sensor (bytes) |
| --- | ---: | ---: | ---: |
| Always baseline | 0 / 0 / 1,200,256 | 48 / 0 / 1,200,012 | 48 / 0 / 196,608 |
| Always option | 96 / 0 / 787,552 | 48 / 0 / 1,730,802 | 48 / 0 / 332,932 |
| Old history | 72 / 0 / 890,722 | 48 / 0 / 1,329,807 | 44 / 0 / 241,347 |
| Signal only | 64 / 56 / 939,028 | 69 / 56 / 1,241,509 | 38 / 56 / 303,276 |
| Always check | 61 / 96 / 958,406 | 75 / 96 / 1,302,260 | 52 / 96 / 300,499 |
| Old text plus host checks | 70 / 66 / 910,757 | 75 / 86 / 1,283,805 | 48 / 86 / 306,803 |
| Plugin without readings | 70 / 66 / 910,757 | 75 / 86 / 1,283,805 | 48 / 86 / 306,803 |
| Plugin with interval readings | No readings | No readings | 64 / 90 / 250,890 |

- Sum failed to produce reversals. Indexing always won by this metric. All 26 abstentions led to incorrect scan defaults. The plugin corrected 15 old decisions and lost 17. Target work dropped to 835,692 but the 75,065 pilot steps led to a 2.2% net increase.
- Ordered had 48 wins per plan. The plugin corrected 33 and lost six against history alone. It used 1,142,083 target steps plus 141,722 pilot steps, a 3.5% net reduction. On reported changes it improved from 12 to 27 of 32. Two biased samples still led to just 2/16 correct. Always scanning and the signal-only policy both used less work overall.
- Sensor with readings corrected 30 and lost ten against history alone. Compared with the same plugin without readings, 16 choices improved and none worsened. Four improvements came from checking apparently matching conditions with changed intervals. Twelve came from falling back when pilots did not represent the current interval. The host default explains those twelve hits. The plugin rejected 32 sets of pilots and the fallback was right only half the time. On hidden-noise targets it scored **0/16**, below history alone at 8/16. Target volume was 213,140 bytes. Including 37,750 pilot bytes raised total volume 4.0% above history alone and above always bit packing.

With identical measurements and no numeric condition, a host implementing the same policy on the old text tied the plugin in every decision. The new interface makes those checks reusable and revalidates their sources. It does not establish superior model reasoning. The sensor difference depends on additional information and a known tolerance. A host could implement that guard itself. The study cannot show that an agent will select an informative signal, notice an invisible regime change or obtain representative measurements. A more frequent correct choice does not guarantee lower cost.

### Tool overhead

For the sensor arm, median first decision reads after history creation were 17.63 ms on the old wheel and 17.38 ms with checks (eight profiles each). Subsequent reads were 15.18 and 14.58 ms (88 each). The latter arm also spent a median 14.56 ms per subsequent plan and 14.46 ms per subsequent comparison (88 and 84 calls). Median initial compact JSON grew from 1,030.5 to 1,464.5 characters, excluding schema and follow-ups. First reads exclude startup. Runs were sequential, single-client and local. Small timing differences do not establish a speedup.

### Reproduce

Use Python 3.12.16 and SQLite 3.53.1 for the recorded step counts. Build each wheel separately with the locked embedded dependencies. Use the candidate evaluation directory for both, running from a labelled working directory with the selected environment active and temporary storage available. Repeat with `sum` and `ordered` without the environment flag. The scorer calls the two fixed choices scan and index even for sensor data, where they mean bit packing and run encoding.

```sh
p=evaluations/decision_checks
# With the old installation active
python -IB "$p/probe.py" sensor > "$scratch/old.jsonl"
# With the candidate active
python -IB "$p/probe.py" sensor > "$scratch/plain.jsonl"
python -IB "$p/probe.py" sensor --environment > "$scratch/checked.jsonl"
python -IB "$p/score.py" "$scratch/old.jsonl" "$scratch/plain.jsonl"
python -IB "$p/score.py" "$scratch/old.jsonl" "$scratch/checked.jsonl"
```

Both installed payloads matched source and generated inputs (201 old, 202 final). The local wheel SHA-256 values were `90b2857a9645c68a83d38230f0b9cb7e5ba9961e4fef1f15e8ce21c01aebe43c` and `42420d967dcd2fa902c64871597f99883fda935d61f0f3c64349d3947979ae74`. These results do not qualify native platforms, long-term behavior or release gates.
