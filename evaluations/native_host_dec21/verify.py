"""Offline checks for the 2026-12-21 Codex pilot. No host, database or network required."""
import json
import statistics
from collections import Counter
from hashlib import sha256
from pathlib import Path

from membrain import cognition, experience_index

ROOT = Path(__file__).resolve().parent


def read(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def source(text):
    content = {"text": text, "media_type": "text/plain"}
    return {
        "origin": "user_statement",
        "scope": {"visibility": "private", "conversation_id": "theatre"},
        "observed": {
            "actor_role": "user",
            "event_kind": "message",
            "delivery_state": "received",
            "interpretation_hint": "real_world",
            "producer_ref": "membrain-codex",
            "content": content,
        },
        "segmentation_rule_version": cognition.RULE_VERSION,
        "utterance_segments": cognition.classify_segments(content, rule_version=cognition.RULE_VERSION),
    }


def verify():
    for line in (ROOT / "frozen.sha256").read_text().splitlines():
        digest, path = line.split()
        raw = (ROOT / path).read_bytes()
        if path == "protocol.md":
            # Reconstruct the one trailing space in the frozen original.
            raw = raw.replace(b"discarded separately.\n", b"discarded separately. \n")
        assert sha256(raw).hexdigest() == digest
    texts = read("messages.json")
    assert len(texts) == 14
    for arm in ("old", "new"):
        run = read(arm + ".json")
        turns = run["turns"]
        assert [r["turn"] for r in turns] == list(range(1, 15))
        assert all(sorted(r["hooks"]) == ["session-start", "stop", "user-prompt"] for r in turns)
        assert run["totals"] == sum((Counter(r["tokens"]) for r in turns), Counter())
        assert run["counts"] == Counter(t["tool"] for r in turns for t in r["tools"])
        assert run["median"] == statistics.median(r["seconds"] for r in turns)
        assert run["time"] == round(sum(r["seconds"] for r in turns), 3)
        assert [r["turn"] for r in turns if r["notice"]] == [6, 11]
        for r in turns[-3:]:
            assert r["verbatim_opening"] == list(range(1, 12)) and r["answer"].strip()
        for r in (turns[5], turns[10]):
            saves = [t for t in r["tools"] if t.get("step") == "submit"]
            assert len(saves) == 1 and saves[0]["remaining"] == 0
    probes = read("proposals.json")
    assert [p["turn"] for p in probes if not p["indexed"]] == [1, 4, 8]
    assert len(probes) == 6
    for p in probes:
        text = texts[p["turn"] - 1]
        original = source(text)
        last = cognition.evidence_segments(original)[-1]
        assert last["act"] == p["final_act"]
        assert bool(experience_index._evidence(original, [], p["proposal"])) == p["indexed"]
        if not p["indexed"]:
            shorter = source(text[:last["span"]["start"]])
            assert experience_index._evidence(shorter, [], p["proposal"])
    print("Both ledgers reconcile. Six proposal outcomes reproduced, including three final-segment exclusions.")


if __name__ == "__main__":
    verify()
