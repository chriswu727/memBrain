# Finding the original during host review

The [fixture](blind.json) contains ten held-out synthetic tasks from an independent author, each with three conversations. The user reports using one tool, switching to another, then stopping the second. Two volunteer schedules concern different regattas. Two hive measurements concern different properties at the same apiary. The sample was opened after freezing both installed runtimes.

## Results

| Review schedule | Build | First original offered on switch | On stop | Any stop comparison | Complete three-source stop | From one selected source |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| One batch | #87 | n/a | n/a | 10/10 | 0/10 | 0/30 |
| One batch | Candidate | n/a | n/a | 10/10 | 10/10 | 30/30 |
| Split | #87 | 4/10 | 0/10 | 4/10 | 0/10 | 0/30 |
| Split | Candidate | 8/10 | 7/10 | 9/10 | 7/10 | 21/30 |

All four runs accepted 30/30 individual annotations. In one batch the old pair can identify the stop. The improvement is preserving the initial choice with it. In split reviews each build offered 40 earlier messages in total. The relevant first original appeared 4/20 times on #87 and 15/20 on the candidate. This counts what the service offered **before** the scripted host chose a link. Later offers depend on earlier choices.

The split candidate missed both opportunities to offer the first original for hive weight and family dental appointments. The host could still pair the switch and stop. For bicycle commuting it saw the first report on the switch but missed it on the stop. The comparison covered only the switch. A conditional history can miss a later change even when the individual message is stored. Limited slots, competing tasks and cross-language phrasing remain obstacles.

The one-batch payload grew from 9,580 to 10,316 characters (+7.7%). Across eleven split reviews it grew from 41,180 to 45,676 (+10.9%). These are total Unicode characters of the compact JSON returned by the first tool call in each review, including instructions and batch-local session numbers. The candidate adds no tool calls. No latency or token cost was measured.

## Method and limits

Use the same [probe](../discovery_probe.py) and fixture for each separately installed `[embedded]` wheel. The runs used WSL Linux, Python 3.12.16, identical locked dependencies, temporary PostgreSQL, loopback HTTP and the stateful MCP tool. Each run used a fresh profile with default budgets.

```sh
"$VIRTUAL_ENV/bin/python" -IB evaluations/discovery_probe.py evaluations/discovery/blind.json --packed
"$VIRTUAL_ENV/bin/python" -IB evaluations/discovery_probe.py evaluations/discovery/blind.json
```

- In one batch, interleave the ten tasks by stage. The host groups all three reports when the tool advertises that operation. Otherwise it pairs each switch with the stop.
- In split mode, seed ten initial reports together. Then review two switches per batch in reverse pair order and two stops per batch in forward pair order. Three unrelated requests bring each later batch to the normal five-message threshold. The host can cite the first report only if offered. Otherwise it tries the switch if available.
- Score a complete history only if a conditional host-reviewed comparison contains the exact three event IDs in sequence and infers a stop. Also select each event ID separately through the timeline API and require the comparison plus both additional originals. These correlated selections measure evidence expansion after a hit. They do not measure free-text search.
- The host supplies correct roles, cues and task identity from the fixture. No live model ran. Every task ends in a stop. The probe cannot estimate false stops, mistaken host associations or autonomous interpretation in real sessions. The integration suite separately checks ambiguity, withdrawal, conflicting group claims and a return to a prior choice through MCP.

| Wheel | SHA-256 |
| --- | --- |
| #87 (`3414ac0ab07867b73e9f2672db84d629e8a43243`) | `da5d1475f19a88b46a6e0ccf5b78f0497e3c99380900f8176116ac8c31bdc1a8` |
| Candidate | `a35701a9c555a466f9f1cffc88e67a0c4661b8c95ff9fa513e280c67f62f9a43` |
