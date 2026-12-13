"""Compare intact reports as a question about two purposes, never a stored equivalence.

Work only with the local encoder on the selected quotes. Do not cache them, embed values
or cues, join projects, or follow a chain from one possible paraphrase to another.
"""
from collections import Counter
from itertools import combinations
from math import dist, hypot, isclose

from .embeddings import EmbeddingRequest

MAX_PURPOSES = 8
# Operating points for this specific query encoder. Cosine is not a probability.
MIN_WORD_SCORE = 0.895
MIN_HAN_SCORE = 0.915
# Symmetric paraphrase model, calibrated separately from the retrieval space.
MIN_PARAPHRASE_SCORE = 0.74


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
    # Both encoders return L2-normalized vectors.
    return 1 - dist(vectors[a], vectors[b]) ** 2 / 2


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
    from .local_embeddings import LocalEmbeddingProvider
    from .vector_jobs import _validate_result

    if not isinstance(provider, LocalEmbeddingProvider):
        return []
    texts = sorted({text for _, _, left, right, _ in options for text in (left, right)})
    encoder = getattr(provider, "purpose_encoder", None)
    try:
        if encoder is None:
            request = EmbeddingRequest(tuple(texts), purpose="query")
            result = provider(request)
            _validate_result(provider, request, result)
            rows = result.vectors
        else:
            rows = encoder(texts)
            if any(len(row) != 384 or not isclose(hypot(*row), 1.0, abs_tol=1e-5) for row in rows):
                return []
        vectors = dict(zip(texts, rows, strict=True))
        matches = [(a, b) for a, b, left, right, threshold in options
                   if _similarity(vectors, left, right) >= (
                       threshold if encoder is None else MIN_PARAPHRASE_SCORE)]
    except Exception:
        return []  # The original messages and literal histories are still available.
    counts = Counter(key for pair in matches for key in pair)
    return [(a, b) for a, b in matches if counts[a] == counts[b] == 1]
