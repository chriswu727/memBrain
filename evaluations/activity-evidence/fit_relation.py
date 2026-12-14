"""Fit the local activity comparison on previously published same-language synthetic tasks."""
import json
from pathlib import Path

import numpy as np

from membrain import experience_comparisons as compare
from membrain import local_embeddings

ROOT = Path(__file__).resolve().parents[2]


def samples(provider, folds):
    for name in folds:
        path = ROOT / f"evaluations/purpose-inference/unseen-{name}.json"
        for row in json.loads(path.read_bytes()):
            left, right = sorted(x.casefold() for x in row["purposes"])
            threshold = compare._threshold(left, right)
            if left.isascii() != right.isascii():
                continue
            vectors = compare._query(provider, [left, right])
            accepted = threshold is not None and compare._similarity(vectors, left, right) >= threshold
            terms = compare._query(provider, sorted(set(compare._parts(left) + compare._parts(right))))
            yield compare._alignment(left, right, vectors, terms), row["expected"] != "none", accepted


def fit(rows):
    """Penalized logistic regression. Normalize the separating direction to unit cosine weight."""
    features, gold, _ = map(np.asarray, zip(*rows, strict=True))
    z = np.column_stack([np.ones(len(gold)), (features - features.mean(0)) / features.std(0)])
    penalty = np.diag([.05] + [2.] * features.shape[1])
    weights = np.zeros(z.shape[1])
    for _ in range(8):
        p = 1 / (1 + np.exp(-z @ weights))
        hessian = z.T @ (z * (p * (1 - p))[:, None]) + penalty
        weights -= np.linalg.solve(hessian, z.T @ (p - gold) + penalty @ weights)
    raw = weights[1:] / features.std(0)
    return (raw / raw[0]).round(6)


def main():
    model = local_embeddings.installed(Path.home() / ".cache/membrain/eval-embedding-model")
    with local_embeddings.LocalEmbeddingProvider(model) as provider:
        train = list(samples(provider, "abcd"))
        weights = fit(train)
        print(weights.tolist())
        for subset in [train, list(samples(provider, "ef"))]:
            for cutoff in [0, .65, .675, .725]:
                keep = [y for x, y, eligible in subset if eligible and (not cutoff or x @ weights >= cutoff)]
                print(len(subset), cutoff, sum(keep), len(keep) - sum(keep))


if __name__ == "__main__":
    main()
