"""Compare intact reports as a question about two purposes, never a stored equivalence.

Work only with the local encoder on the selected quotes. Do not cache them, embed values
or cues, join projects, or follow a chain from one possible paraphrase to another.
"""
from collections import Counter
from itertools import combinations
from math import dist, isfinite

from .embeddings import EmbeddingRequest

MAX_PURPOSES = 8
# Never truncate the alternatives to fit the budget. Doing so could make a match look unique.
MAX_INFERENCES = 3
# Minimum Yes minus No logit for the pinned export and fixed prompt. Not a probability.
MIN_MARGIN = 15.0
# Operating points for this specific query encoder. Cosine is not a probability.
MIN_WORD_SCORE = 0.895
MIN_HAN_SCORE = 0.915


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


def pairs(provider, groups):
    """Return only isolated pairs. Multiple possible matches leave the evidence separate."""
    if not provider or not 2 <= len(groups) <= MAX_PURPOSES:
        return []
    from .local_embeddings import LocalEmbeddingProvider

    if not isinstance(provider, LocalEmbeddingProvider):
        return []
    encoder = getattr(provider, "purpose_encoder", None)
    options = []
    for a, b in combinations(sorted(groups), 2):
        scope, left, _ = groups[a]
        other, right, _ = groups[b]
        if scope != other:
            continue
        if encoder is not None:
            if _comparable(left, right):
                options.append((a, b, left, right, MIN_MARGIN))
        elif threshold := _threshold(left, right):
            options.append((a, b, left, right, threshold))
    if not options:
        return []
    if encoder is not None and len(options) > MAX_INFERENCES:
        return []
    try:
        if encoder is None:
            matches = _retrieval_matches(provider, options)
        else:
            matches = []
            for a, b, left, right, threshold in options:
                margin = encoder(left, right)
                if type(margin) is not float or not isfinite(margin):
                    return []
                if margin >= threshold:
                    matches.append((a, b))
    except Exception:
        return []  # The original messages and literal histories are still available.
    counts = Counter(key for pair in matches for key in pair)
    return [(a, b) for a, b in matches if counts[a] == counts[b] == 1]


def _comparable(left, right):
    """Only plain quoted activities can enter the prompt. Reordered terms may reverse roles."""
    def units(text):
        if text.isascii():
            words = text.split(" ")
            return words if all(word.isalpha() for word in words) else []
        return list(text) if len(text) >= 2 and all("\u3400" <= c <= "\u9fff" for c in text) else []

    a, b = units(left), units(right)
    return bool(a and b and Counter(a) != Counter(b))


def _retrieval_matches(provider, options):
    from .vector_jobs import _validate_result

    texts = sorted({text for _, _, left, right, _ in options for text in (left, right)})
    request = EmbeddingRequest(tuple(texts), purpose="query")
    result = provider(request)
    _validate_result(provider, request, result)
    vectors = dict(zip(texts, result.vectors, strict=True))
    return [(a, b) for a, b, left, right, threshold in options
            if _similarity(vectors, left, right) >= threshold]
