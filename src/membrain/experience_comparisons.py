"""Compare intact reports as a question about two purposes, never a stored equivalence.

Work only with the local encoder on the selected quotes. Do not cache them, embed values
or cues, join projects, or follow a chain from one possible paraphrase to another.
"""
from collections import Counter
from itertools import combinations
from math import dist

from .embeddings import EmbeddingRequest

MAX_PURPOSES = 8
# Operating points for this specific query encoder. Cosine is not a probability.
MIN_WORD_SCORE = 0.895
MIN_HAN_SCORE = 0.915
# Normalized logistic slopes fitted on synthetic activity pairs in evaluations/activity-evidence.
_ALIGNMENT_WEIGHTS = (1.0, -3.129421, -0.792327, -0.719681, -0.442263)
MIN_ALIGNMENT = .65


def _threshold(left, right):
    """Reject near copies that change one detail, even when cosine is very high.

    A word or short Han expression inserted into an otherwise identical activity
    can change its object, beneficiary or direction. Treat that as insufficient
    evidence. Rewordings may share little surface text at all.
    """
    if left.isascii() and right.isascii():
        a, b = left.split(), right.split()
        if not all(w.isalpha() for w in a + b) or (len(a) == len(b) == 1):
            return None
        slot, threshold = 1, MIN_WORD_SCORE
    elif all("\u3400" <= ch <= "\u9fff" for ch in left + right):
        a, b = list(left), list(right)
        if min(len(a), len(b)) < 2:
            return None
        slot, threshold = 2, MIN_HAN_SCORE
    else:
        return None
    # Bag-of-words similarity is blind to direction (e.g. translating X into Y vs Y into X).
    if Counter(a) == Counter(b):
        return None
    # Preserve the object of a shared action. A longer noun alone is not a restatement.
    same_start = a[0] == b[0]
    while a and b and a[0] == b[0]:
        a.pop(0)
        b.pop(0)
    if same_start and not set(a).intersection(b):
        return None
    while a and b and a[-1] == b[-1]:
        a.pop()
        b.pop()
    if not a or not b:
        return None
    if max(len(a), len(b)) <= slot:
        # Two independent short expressions get a stricter threshold. Any shared
        # prefix or suffix here makes the difference ambiguous.
        if slot == 2 and len(left) == len(right) == 2 and not set(left).intersection(right):
            return 0.95
        return None
    return threshold


def _similarity(vectors, a, b):
    # Local E5 returns L2-normalized vectors.
    return 1 - dist(vectors[a], vectors[b]) ** 2 / 2


def _parts(text):
    return text.split() if text.isascii() else list(text)


def _alignment(left, right, vectors, terms):
    """Symmetric features. High whole-purpose similarity alone can reflect parallel wording."""
    import numpy as np

    x, y = (np.asarray(vectors[t]) for t in (left, right))
    u, v = (np.asarray([terms[w] for w in _parts(t)]) for t in (left, right))
    # A component that fits its own purpose better than the other can indicate a changed argument.
    gap = (x - y) @ (u.mean(0) - v.mean(0)) / 2
    similarity = np.clip((u @ v.T - .88) / .12, 0., 1.)
    i, j = np.indices(similarity.shape)
    distance = np.abs((i + .5) / len(u) - (j + .5) / len(v))
    # Discount continuous runs of shared wording and both loose and close positional alignment.
    size = len(u) + len(v)
    loose, close = ((similarity**2 * np.exp(-rate * distance)).sum() / size for rate in (4, 40))
    runs = (similarity[1:, 1:] * similarity[:-1, :-1]).sum() / size
    return np.array([x @ y, gap, loose, runs, close])


def _query(provider, texts):
    from .vector_jobs import _validate_result

    request = EmbeddingRequest(tuple(texts), purpose="query")
    result = provider(request)
    _validate_result(provider, request, result)
    return dict(zip(texts, result.vectors, strict=True))


def pairs(provider, groups):
    """Return only isolated pairs. Multiple possible matches leave the evidence separate."""
    if not provider or not 2 <= len(groups) <= MAX_PURPOSES:
        return []
    options = []
    for a, b in combinations(sorted(groups), 2):
        scope, left, _ = groups[a]
        other, right, _ = groups[b]
        if scope == other and (threshold := _threshold(left, right)):
            options.append((a, b, left, right, threshold))
    if not options:
        return []
    from . import activity_semantics
    from .local_embeddings import LocalEmbeddingProvider

    if not isinstance(provider, LocalEmbeddingProvider):
        return []
    texts = sorted({text for _, _, left, right, _ in options for text in (left, right)})
    try:
        vectors = _query(provider, texts)
        matches = [(a, b) for a, b, left, right, threshold in options
                   if _similarity(vectors, left, right) >= threshold]
        counts = Counter(key for pair in matches for key in pair)
        isolated = [(a, b) for a, b in matches if counts[a] == counts[b] == 1]
        # A veto cannot turn an ambiguous triangle into an accepted pair.
        if not isolated or not activity_semantics.enabled(provider):
            return isolated
        parts = [_parts(groups[key][1]) for pair in isolated for key in pair]
        terms = sorted({word for part in parts for word in part})
        if len(terms) > 64 or any(len(part) > 32 for part in parts):
            return []
        components = _query(provider, terms)
        return [(a, b) for a, b in isolated
                if _alignment(groups[a][1], groups[b][1], vectors, components) @ _ALIGNMENT_WEIGHTS >= MIN_ALIGNMENT]
    except Exception:
        return []  # The original messages and literal histories are still available.
