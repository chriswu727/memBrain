"""Fit fixed readouts on synthetic sources, keeping task and tool constant across contrasts."""
import importlib.util
import json
import random
from pathlib import Path

import numpy as np

from membrain import activity_semantics as reader
from membrain import local_embeddings
from membrain.choices import report_spans

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("prior_fit", HERE.parent / "semantic-activities/fit.py")
prior = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(prior)


def augment():
    """Vary predicate and ordering separately from ownership and occurrence. Offline only."""
    rng = random.Random(711)
    for language in ("en", "zh"):
        pool = json.loads((HERE / f"{language}.json").read_bytes())
        choices = [(mode, action) for mode in reader.MODES for action in pool[mode]]
        material = sorted({(r["purpose"], r["value"]) for text, r in prior.examples() if r
                           and any("\u3400" <= c <= "\u9fff" for c in text) == (language == "zh")})
        rng.shuffle(material)
        for i, (purpose, value) in enumerate(material * 3):
            mode, action = rng.choice(choices)
            if language == "en":
                prefix = "for " if purpose.split()[0].endswith("ing") else "to "
                noun = ("" if value[0].isupper() else "an " if value[0] in "aeiou" else "a ") + value
                clause = rng.choice(["{actor} {action} " + noun + " " + prefix + purpose + ".",
                                     prefix.capitalize() + purpose + ", {actor} {action} " + noun + "."])
            else:
                clause = rng.choice(["{actor}{action}" + value + "来" + purpose + "。",
                                     purpose + "，{actor}{action}" + value + "。",
                                     "{actor}{action}" + value + purpose + "。"])
            annotation = dict(purpose=purpose, value=value, action=action, mode=mode)
            actor = pool["actor"]
            text = clause.format(actor=actor, action=action)
            if not report_spans(text, annotation):
                continue
            positive = rng.choice(pool["context"]).format(text) if i % 2 else text
            if report_spans(positive, annotation):
                yield positive, annotation
            if i % 3 == 0:
                yield rng.choice(pool["cancel"]).format(text), None
            elif i % 3 == 1:
                yield clause.format(actor=rng.choice(pool["others"]), action=action), None
            else:
                yield clause.format(actor=actor, action=rng.choice(pool["hypothetical"]).format(action)), None


def messages():
    data = {t: r for t, r, _ in prior.training()}
    for t, r in augment():
        if t in data and data[t] != r:
            raise ValueError("Contradictory labels")
        data[t] = r
    return data


def fit_roles(tokens, roles):
    """Fit a shared nonlinear token representation for membership, start and end decisions."""
    rng = np.random.default_rng(931)
    x, y = np.asarray(tokens, dtype=np.float32), np.asarray(roles, dtype=np.float32)
    mean, scale = x.mean(0), x.std(0).clip(min=0.015)
    x = (x - mean) / scale
    hidden = 48
    params = [rng.normal(0, (2 / x.shape[1])**.5, (x.shape[1], hidden)).astype("f"),
              np.zeros(hidden, "f"), rng.normal(0, hidden**-.5, (hidden, y.shape[1])).astype("f"),
              np.zeros(y.shape[1], "f")]
    first, second = [[np.zeros_like(w) for w in params] for _ in range(2)]
    step = 0
    for epoch in range(9):
        order = rng.permutation(len(x))
        for start in range(0, len(x), 384):
            ids = order[start:start + 384]
            batch = x[ids]
            w, b, v, c = params
            h = np.maximum(0, batch @ w + b)
            diff = reader.activate(h @ v + c) - y[ids]
            residual = (diff @ v.T) * (h > 0)
            gradients = [batch.T @ residual, residual.sum(0), h.T @ diff, diff.sum(0)]
            step += 1
            rate = .0025 * (.35 if epoch >= 6 else 1) * (1 - .999**step)**.5 / (1 - .9**step)
            for p, g, m, s in zip(params, gradients, first, second, strict=True):
                g /= len(ids)
                m *= .9
                m += .1 * g
                s *= .999
                s += .001 * g**2
                p -= rate * m / (np.sqrt(s) + 1e-8)
    w = w / scale[:, None]
    return [np.vstack((w, b - mean @ w)).astype(float).round(6),
            np.vstack((v, c)).astype(float).round(6)]


def fit(provider):
    tokens, roles, summaries, cases, labels = [], [], [], [], []
    for text, annotation in messages().items():
        data = reader.features(provider, text)
        if not data:
            continue
        offsets, states, summary = data
        cases.append(states)
        labels.append([float(bool(annotation))])
        summaries.append(summary)
        if annotation and (y := prior.labels(text, annotation, offsets)) is not None:
            tokens.extend(states)
            roles.extend(y)
    print(len(labels), "messages,", int(sum(x[0] for x in labels)), "positive,", len(tokens), "labeled tokens")
    token = fit_roles(tokens, roles)
    local = [reader.action_context(states, reader.token_scores(states, token)) for states in cases]
    return token, prior.ridge(summaries, labels, 2.0), prior.ridge(local, labels, 3.0)


def main():
    package = HERE.parents[1] / "src/membrain"
    if Path(reader.__file__).resolve().parent != package or reader.VERSION != 3:
        raise SystemExit("Training requires this checkout's version 3 reader.")
    out = package / "resources/activity-readout.json"
    if out.resolve() != out:
        raise SystemExit("Refusing a redirected weights path.")
    model = local_embeddings.installed(Path.home() / ".cache/membrain/eval-embedding-model")
    with local_embeddings.LocalEmbeddingProvider(model) as provider:
        token, validity, actual = fit(provider)
    payload = {"version": reader.VERSION, "encoder": local_embeddings.SPACE.model_version, "labels": reader.LABELS,
               "tokens": [t.tolist() for t in token], "report": validity.ravel().round(6).tolist(),
               "action": actual.ravel().round(6).tolist()}
    out.write_text(json.dumps(payload, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
