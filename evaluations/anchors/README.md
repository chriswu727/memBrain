# Following one task across changes of wording

The [new sample](blind.json) was held out until the runtime was frozen. The host reviews four messages per batch across six batches, each message from a different conversation. The first two histories concern audio cleanup and product photography. Both change from A to B, try C once, stop B, then report A twice. A third history ends in conflicting choices. A fourth stops a tool for styling captions, a different task from timing captions.

Run the same [probe](../continuity_probe.py) from this revision against each installed `[embedded]` wheel in a fresh environment. The second command reuses the [previous sample](../continuity/README.md) to compare the cost of showing identical evidence.

```sh
"$VIRTUAL_ENV/bin/python" -IB evaluations/continuity_probe.py evaluations/anchors/blind.json --linked
"$VIRTUAL_ENV/bin/python" -IB evaluations/continuity_probe.py evaluations/continuity/blind.json
```

Both runs used WSL Linux, Python 3.12.16, temporary PostgreSQL on loopback and identical dependencies, input order and default budgets. Host judgments are **scripted**. The host supplies quoted roles, modes, cues and which reports describe the same task. In linked mode it asks for a direct link only when the service offers the first original, excluding the unrelated stop. It never supplies a return label. The service validates sources, reconstructs changes and returns cited context. No model ran. This tests what the plugin can do given those judgments. It cannot measure whether a live agent makes them correctly.

## Installed results

Each positive search must show all six original messages, a tentative return and an unconfirmed current choice. Linked searches also require the qualification "If the purposes match". Six searches per history are correlated. Only two positive histories were new.

| Sample | Build | Reports accepted | Complete positive searches | Returns on controls | Positive session starts | Direct hits |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| New wording | #86 | 23/24 | 0/12 | 0/12 | 0/2 | 23/24 |
| New wording | Candidate | 23/24 | 12/12 | 0/12 | 2/2 | 23/24 |
| Identical wording | #86 | 21/24 | 12/12 | 0/12 | 2/2 | 24/24 |
| Identical wording | Candidate | 21/24 | 12/12 | 0/12 | 2/2 | 24/24 |

Both builds missed the second spelling query. No search in the new sample included another history's original. The candidate returned an uncertain comparison over four reports for spelling and a change over three for captions. The initial original can lose a slot when several tasks compete for four places. Neither control had complete evidence, so zero false returns does not establish conflict resolution. On the repeated sample both builds withheld both control histories and included an unrelated original in one control search.

| Sample | Mean positive search characters, #86 | Candidate | Six review payloads, #86 | Candidate |
| --- | ---: | ---: | ---: | ---: |
| New wording | 662.2 | 970.0 | 25,029 | 21,317 |
| Identical wording | 1,446.5 | 1,014.5 | 21,334 | 17,760 |

New wording required 46.5% more search context to show the recovered evidence. With the same six originals the shorter rendering saved 432 characters per search (29.9%). Review payloads count Unicode characters in compact JSON without ASCII escaping. The new sample went from 6 to 17 link requests and 1,140 to 1,576 characters of earlier original text. These counts do not measure latency, model tokens or general accuracy.

| Installed wheel | SHA-256 |
| --- | --- |
| #86 (`1a8ed8ca258f1df3d4e614a887b9acf26fb7e8ae`) | `b0cdb69515218ab23de38b53fcbf2808da43288a78195615179a567949a4a8e9` |
| Candidate | `da5d1475f19a88b46a6e0ccf5b78f0497e3c99380900f8176116ac8c31bdc1a8` |
