# Returning to an earlier choice

The two positive histories follow A, a switch to B, a one-off C, a stop of B and two later uses of A. One control ends with conflicting choices. The other uses a previously unseen choice twice. Each group has an identical verbatim purpose across six different conversations. The host supplies exact quotes, modes and individual search cues. It supplies no return label. The service must reconstruct the change.

Run the same [probe](../continuity_probe.py) and JSON files against each installed `[embedded]` wheel. The probe starts a temporary brain on loopback, captures messages through the host, uses six separate MCP reviews, checks session start, and queries from each of the six stages. It stops the service and discards the synthetic profile. No model or subscription is involved.

```sh
for sample in development blind
do
    "$VIRTUAL_ENV/bin/python" -IB evaluations/continuity_probe.py "evaluations/continuity/$sample.json"
done
```

## Installed-wheel results

WSL Linux, Python 3.12.16, embedded PostgreSQL, identical dependencies, inputs, ordering and default context budgets. The baseline is `7cbb798a968fd7c3e4ee21257e690d54763410a3`. Count a positive search only when it shows all six original messages and a tentative return with current choice unconfirmed. Each set contains two positive and two control histories. Six searches over one history are correlated.

| Set | Build | Reports accepted | Positive searches | Returns on controls | Session returns | Direct hits |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Development | Baseline | 24/24 | 0/12 | 0/12 | 0/2 | 24/24 |
| Development | First candidate | 24/24 | 6/12 | 0/12 | 1/2 | 24/24 |
| Development | Final | 24/24 | 12/12 | 0/12 | 2/2 | 24/24 |
| Blind | Baseline | 21/24 | 0/12 | 0/12 | 0/2 | 24/24 |
| Blind | Final | 21/24 | 12/12 | 0/12 | 2/2 | 24/24 |

The first candidate shortened a host's verb phrase in only one word order. The final build preserves an additional end offset and rechecks it. Every use must share a verified reading. Both development controls produced complete histories with an uncertain outcome on the final build.

The blind sample was held back until the final runtime was frozen. Both builds rejected three control annotations and withheld both control histories. No false return appeared, but the blind controls cannot measure conflict resolution on complete evidence. A single control search brought back one unrelated original on both builds. The two positive histories cover inventory snapshots and making patties. Their mean rendered search context grew from 578.1 to 1,446.5 Unicode characters. No latency claim is made. This measures reconstruction given host judgments. Autonomous interpretation, differently worded long histories and general accuracy remain unmeasured.

| Wheel | SHA-256 |
| --- | --- |
| Baseline | `49e25e20d6c46dfd2cb3a67b04de4e501bb75b80fbcc9ba8ee96b98bcefd2d74` |
| First candidate | `210ac807b7613be8271da18c82aef7991d32d5a273292bf40822f91084bbfc8e` |
| Final | `b0cdb69515218ab23de38b53fcbf2808da43288a78195615179a567949a4a8e9` |
