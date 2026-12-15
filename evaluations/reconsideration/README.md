# Revising a choice in the presence of alternatives

A user may be using two tools for the same purpose. An explicit stop concerns the named tool. Repetition by itself does not tell us that the user replaced one with the other.

## Installed comparison

The [held-out sample](blind.json) contains eight tasks in English and Chinese. Each has five separate conversations. Six begin with two uses of A and two of B. In the fifth report the user stops A, explicitly switches to B, or uses A again (two histories each). Two more histories include a one-off B among ordinary uses of A. Within each history the purpose wording stays identical. The fixture came from an independent author and was opened after freezing the code.

The [probe](probe.py) runs the first 32 messages through one ordinary review, then the eight final messages through another. Both builds accepted 40/40 annotations. The script supplies the host's verbatim roles, modes and individual cues. The plugin derives the state, citations and text shown to the agent.

| Stage | Build | Expected state on full selection | Full history from first ID | First report found by cue | All originals and qualified hint by cue |
| --- | --- | ---: | ---: | ---: | ---: |
| Four reports | #88 | 8/8 | 0/8 | 6/8 | 0/8 |
| Four reports | Candidate | 8/8 | 8/8 | 6/8 | 6/8 |
| Five reports | #88 | 6/8 | 4/8 | 6/8 | 2/8 |
| Five reports | Candidate | 8/8 | 8/8 | 6/8 | 6/8 |

The baseline left both explicit stops unresolved. Both builds recognized both switches given all originals. The remaining mixed histories stayed uncertain and both exceptions stayed exceptions. Before the final reports, the candidate's new-session context flagged six unresolved choices and two one-offs. The baseline included no such hints at that stage.

The ID measurement selects the earliest event alone on the timeline. The cue measurement separately calls ordinary prompt recall using the first report's cue. Success requires every original, the expected type of hint and the current choice marked unconfirmed. Both builds returned empty contexts for the glasses and yarn queries at both stages. No search returned another sample task's original. Repeated readings of a task are correlated. The scripts cannot establish live host understanding, final answers, false-positive rates in general use or multilingual generalization.

| Total rendered characters | #88 | Candidate |
| --- | ---: | ---: |
| Eight searches before the last reports | 3,254 | 6,206 |
| Eight searches after the last reports | 4,863 | 6,857 |
| Session opening before | 3,748 | 5,086 |
| Session opening after | 4,818 | 5,801 |

The extra context includes full originals and citations. These Unicode character counts measure neither model tokens nor latency.

## Reproduction

Use the same probe and fixture with each installed `[embedded]` wheel and its active virtual environment. WSL Linux, Python 3.12.16, identical locked dependencies, fresh synthetic profiles, loopback HTTP, embedded PostgreSQL, stateful MCP and default budgets. No model was invoked.

```sh
"$VIRTUAL_ENV/bin/python" -IB evaluations/reconsideration/probe.py
"$VIRTUAL_ENV/bin/python" -IB evaluations/discovery_probe.py evaluations/discovery/blind.json
```

The second command repeats a [known regression sample](../discovery/README.md). The candidate recovered all three bicycle commuting reports including the missed stop. Across ten tasks the first original appeared in 16/20 offers (previously 15/20), complete histories rose from 7 to 8 and stop comparisons from 9 to 10. The hive-weight and dental histories still missed their initial reports. Total review payload grew from 45,676 to 45,774 characters. The previous figures are from the published #88 run, whose wheel digest was reproduced.

| Wheel | SHA-256 |
| --- | --- |
| #88 (`c5a380ebc2c42af5f7cb4467b6c5680aeea3ba96`) | `a35701a9c555a466f9f1cffc88e67a0c4661b8c95ff9fa513e280c67f62f9a43` |
| Candidate | `ad20be57f6d40cead9ebbf07ab3c6865dc0ebf2ff65a36064f4cf5571408e8ae` |
