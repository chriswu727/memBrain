"""Compare intact reports as a question about two purposes, never a stored equivalence.

Work only with the local encoder on the selected quotes. Do not cache them, embed values
or cues, join projects, or follow a chain from one possible paraphrase to another.
"""
from collections import Counter
from itertools import combinations
from math import dist

from .embeddings import EmbeddingRequest

MAX_PURPOSES = 8
# Operating points for the pinned query encoder. Cosine is not a probability.
MIN_SIMILARITY = 0.90
MIN_RESIDUAL = 0.87


def _difference(left, right):
    """Find a stable object and compare the changed words independently of that shared text.

    Different nouns after the same verb or qualifiers on the same object can be almost
    identical in embedding space. Avoid treating those as evidence of equivalence.
    """
    if left.isascii() and right.isascii():
        a, b = left.split(), right.split()
        if len(a) < 2 or len(b) < 2 or not all(w.isalpha() for w in a + b):
            return None
        if a[1:] == b[1:] and a[0].endswith("ing") and b[0].endswith("ing"):
            return a[0], b[0]
        # Same object and activity in a different order, e.g. "expense tracking".
        if len(a) == len(b) == 2:
            from .cognition import _stem

            if (_stem(a[0]) == _stem(b[1]) and _stem(a[1]) == _stem(b[0])
                    and (a[0].endswith("ing") or b[0].endswith("ing"))):
                return left, right
        return None
    if not all("\u3400" <= ch <= "\u9fff" for ch in left + right):
        return None
    # Keep noun modifiers intact. Chinese has no gerund suffix to identify the verb.
    def split(phrase):
        for verb in ("记录", "登记", "记下", "写下", "撰写", "编写", "书写", "跟踪", "追踪", "制作", "准备", "练习",
                     "绘制", "描绘", "拍摄", "整理", "管理", "保存", "阅读", "收听", "写", "记", "做", "画", "读",
                     "听", "练", "拍", "泡", "冲", "煮"):
            if phrase.startswith(verb) and len(phrase) >= len(verb) + 2:
                return verb, phrase[len(verb):]
        return None, phrase

    x, obj = split(left)
    y, other = split(right)
    if x and y and x != y and obj == other:
        return x, y
    return None


def _similarity(vectors, a, b):
    # Local E5 returns L2-normalized vectors.
    return 1 - dist(vectors[a], vectors[b]) ** 2 / 2


def pairs(provider, groups):
    """Return only isolated pairs. Multiple possible matches leave the evidence separate."""
    if not provider or not 2 <= len(groups) <= MAX_PURPOSES:
        return []
    options = []
    for a, b in combinations(sorted(groups), 2):
        scope, left, _ = groups[a]
        other, right, _ = groups[b]
        if scope == other and (delta := _difference(left, right)):
            options.append((a, b, left, right, *delta))
    if not options:
        return []
    from .local_embeddings import LocalEmbeddingProvider
    from .vector_jobs import _validate_result

    if not isinstance(provider, LocalEmbeddingProvider):
        return []
    texts = sorted({part for _, _, *terms in options for part in terms})
    request = EmbeddingRequest(tuple(texts), purpose="query")
    try:
        result = provider(request)
        _validate_result(provider, request, result)
        vectors = dict(zip(texts, result.vectors, strict=True))
        matches = [(a, b) for a, b, left, right, x, y in options
                   if _similarity(vectors, left, right) >= MIN_SIMILARITY
                   and _similarity(vectors, x, y) >= MIN_RESIDUAL]
    except Exception:
        return []  # The original messages and literal histories are still available.
    counts = Counter(key for pair in matches for key in pair)
    return [(a, b) for a, b in matches if counts[a] == counts[b] == 1]
