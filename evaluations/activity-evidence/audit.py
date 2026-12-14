"""Audit overlap and summarize transitions from the saved runs without loading an encoder."""
import hashlib
import json
from collections import Counter
from pathlib import Path

from train import messages

HERE = Path(__file__).resolve().parent


def read(name):
    return json.loads((HERE / name).read_bytes())


def results(name):
    data = read(f"{name}-result.json")
    for filename, digest in (data.get("input_sha256") or data["inputs"]).items():
        if hashlib.sha256((HERE / filename).read_bytes()).hexdigest() != digest:
            raise ValueError("Study input changed")
    return data


def audit(training, actions, prefix, step):
    a, b = [results(prefix + name) for name in ("prior", "current")]
    if a["model"] != b["model"]:
        raise ValueError("Encoder mismatch")
    seen, scores = set(), Counter()
    for file, rows in a["cases"].items():
        transitions = Counter()
        for row, left, right in zip(read(file), rows, b["cases"][file], strict=True):
            if left["id"] != right["id"] or right["id"] != row["id"]:
                raise ValueError("Case order changed")
            text = row["text"].casefold()
            if text in seen or text in training:
                raise ValueError("Repeated message")
            seen.add(text)
            for key in ("scores", "hints"):
                if left["baseline"].get(key) != right["baseline"].get(key):
                    raise ValueError("Default arm changed")
            if row["report"] is None:
                continue
            transition = tuple(s["semantic"]["scores"][step].split(":")[0] for s in (left, right))
            unfamiliar = row["report"]["action"].casefold() not in actions
            scores[unfamiliar, *transition] += 1
            transitions[transition] += 1
        print(file, dict(transitions))
    print("Unfamiliar predicates", {k[1:]: v for k, v in scores.items() if k[0]})
    return seen


if __name__ == "__main__":
    corpus = messages()
    training = {text.casefold() for text in corpus}
    actions = {row["action"].casefold() for row in corpus.values() if row}
    seen = audit(training, actions, "", 1)
    audit(training | seen, actions, "predicates-", 0)
