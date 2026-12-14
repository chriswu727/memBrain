"""Fit small linear readouts over frozen multilingual E5 features using synthetic reports only."""
import json
from pathlib import Path

import numpy as np

from membrain import activity_semantics as decoder
from membrain import local_embeddings
from membrain.choices import report, report_spans

HERE = Path(__file__).resolve().parent


def rows(filename):
    return json.loads((HERE / filename).read_bytes())


def examples():
    """Explicit allowlist. No live database, host transcripts or evaluation folds."""
    for name in ("contrast", "positive"):
        for row in rows(f"{name}.json"):
            yield row["text"], row["report"]
    for scenario in rows("../experience-index/scenarios.json"):
        for turn in scenario["turns"]:
            annotation = turn.get("experience")
            if annotation and annotation["mode"] in decoder.MODES:
                yield turn["text"], annotation
    # Weak supervision from the existing literal reader on older synthetic messages.
    for fold in "acdef":
        for pair in rows(f"../purpose-inference/unseen-{fold}.json"):
            for text, purpose in zip(pair["turns"], pair["purposes"], strict=True):
                label = report(text)
                if label and label["purpose"] == purpose:
                    yield text, label


def training():
    # Pair the same underlying utterance with both supportive and
    # disqualifying context so the gate cannot rely on tool names alone.
    from collections import defaultdict

    contexts = defaultdict(list)
    for row in rows("contexts.json"):
        han = any("\u3400" <= c <= "\u9fff" for c in row["template"])
        contexts[han, row["valid"]].append(row["template"])
    for i, (text, label) in enumerate(dict(examples()).items()):
        yield text, label, False
        if not label:
            continue
        han = any("\u3400" <= c <= "\u9fff" for c in text)
        # Hold the activity, object, and tool fixed while varying the speaker
        # and whether the action actually happened. These are training pairs
        # only. The extractor has no access to the phrases or examples.
        if text.startswith("I ") and text[2:].startswith(label["action"] + " "):
            subject = ("They", "My friend", "She", "Someone else", "Alex", "My colleague")[i % 6]
            yield subject + text[1:], None, True
            yield "I " + ("never", "nearly", "almost", "only pretended I")[i % 4] + text[1:], None, True
        elif text.startswith("我") and text[1:].startswith(label["action"]):
            subject = ("她", "我妹妹", "邻居", "那个人", "我朋友", "同事")[i % 6]
            yield subject + text[1:], None, True
            yield "我" + ("没有", "差点", "本来打算", "只是考虑过")[i % 4] + text[1:], None, True
        for valid in (True, False):
            pool = contexts[han, valid]
            expanded = pool[i % len(pool)].format(text)
            if not valid or report_spans(expanded, label):
                yield expanded, label if valid else None, False


def labels(text, annotation, offsets):
    spans = report_spans(text, annotation)
    if not spans:
        return None
    y = np.zeros(len(offsets), dtype=int)
    for name, (start, end) in spans.items():
        inside = [i for i, (a, b) in enumerate(offsets) if start <= a < b <= end]
        if not inside or offsets[inside[0]][0] != start or offsets[inside[-1]][1] != end:
            return None
        y[inside] = decoder.LABELS.index(annotation["mode"] if name == "action" else name)
    # Train distinct boundary readouts so the decoder need not treat the
    # unrelated words before or after an activity as part of its arguments.
    tags = np.eye(len(decoder.LABELS))[y]
    start = tags[:, 1:] * (y != np.r_[0, y[:-1]])[:, None]
    end = tags[:, 1:] * (y != np.r_[y[1:], 0])[:, None]
    return np.hstack((tags, start, end))


def ridge(features, targets, penalty):
    """Multivariate ridge with an unpenalized intercept. Fold centering into the intercept."""
    x = np.asarray(features, dtype=np.float64)
    y = np.asarray(targets, dtype=np.float64)
    centered = x - x.mean(0)
    weights = np.linalg.solve(centered.T @ centered + penalty * np.eye(x.shape[1]), centered.T @ (y - y.mean(0)))
    return np.vstack((weights, y.mean(0) - x.mean(0) @ weights))


def fit(provider):
    tokens, roles, utterances, valid = [], [], [], []
    actions, actual = [], []
    for text, annotation, paired in training():
        data = decoder.features(provider, text)
        if not data:
            continue
        offsets, states, summary = data
        actions.append(states)
        actual.append([float(bool(annotation))])
        if not paired:
            utterances.append(summary)
            valid.append([float(bool(annotation))])
        if annotation and (y := labels(text, annotation, offsets)) is not None:
            tokens.extend(states)
            roles.extend(y)
    print(len(utterances), "messages,", int(sum(x[0] for x in valid)), "positive,", len(tokens), "labeled tokens")
    token = ridge(tokens, roles, 4.0).round(6)
    local = [decoder.action_context(states, states @ token[:-1] + token[-1]) for states in actions]
    return token, ridge(utterances, valid, 1.0), ridge(local, actual, 3.0)


def main():
    if decoder.VERSION != 2:
        raise SystemExit("Use the matching v2 checkout or train the current reader with activity-evidence/train.py.")
    model = local_embeddings.installed(Path.home() / ".cache/membrain/eval-embedding-model")
    with local_embeddings.LocalEmbeddingProvider(model) as provider:
        token, validity, actual = fit(provider)
    payload = {"encoder": local_embeddings.SPACE.model_version, "labels": decoder.LABELS,
               "tokens": token.tolist(), "report": validity.ravel().round(6).tolist(),
               "action": actual.ravel().round(6).tolist()}
    out = Path(decoder.__file__).parent / "resources/activity-readout.json"
    out.write_text(json.dumps(payload, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
