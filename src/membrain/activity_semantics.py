"""Read contiguous activity arguments from the pinned local encoder's contextual states.

Only synthetic supervision is used for fitting. No vocabulary, user examples or
intermediate activations are saved by the runtime.
"""
from __future__ import annotations

import json
import math
from functools import cache
from pathlib import Path

from .choices import report_spans
from .local_embeddings import PREFIXES, SPACE, LocalEmbeddingProvider

MODES = ("use", "switch", "stop")
LABELS = ("outside", "purpose", "value", *MODES)
MAX_TOKENS = 96
MAX_REPORTS = 20  # Upper bound on local passes per cue write.
VERSION = 3
VERSIONS = frozenset((2, VERSION))  # Existing linear interpretations retain their original provenance.


def enabled(provider):
    return (isinstance(provider, LocalEmbeddingProvider) and getattr(provider, "activity_inference", False) is True
            and provider.ready)


def features(provider, text):
    """Preserve tokenizer offsets. One sequence per pass keeps int8 scaling independent of other messages."""
    import numpy as np

    prefix = PREFIXES["document"]
    session, tokenizer = provider._load()
    encoded = tokenizer.encode(prefix + text)
    if len(encoded.ids) > MAX_TOKENS or encoded.overflowing:
        return None
    offsets = []
    for i, (start, end) in enumerate(encoded.offsets):
        left, right = max(0, start - len(prefix)), end - len(prefix)
        while left < right and text[left].isspace():
            left += 1
        if left < right:
            offsets.append((i, left, right))
    if not offsets:
        return None
    ids = np.array([encoded.ids], dtype=np.int64)
    hidden = provider._hidden(session, ids, np.ones_like(ids))[0]
    index = np.array([i for i, _, _ in offsets])
    # Adjacent states carry word-boundary and argument-boundary information.
    tokens = np.concatenate((hidden[index], hidden[index - 1], hidden[index + 1]), axis=1)
    values = hidden[index]
    summary = np.concatenate((values.mean(axis=0), values.max(axis=0), values.min(axis=0)))
    return [(left, right) for _, left, right in offsets], tokens, summary


@cache
def _weights():
    """Only the shipped coefficients are reused across calls."""
    import numpy as np

    raw = json.loads((Path(__file__).parent / "resources/activity-readout.json").read_bytes())
    if raw["encoder"] != SPACE.model_version or tuple(raw["labels"]) != LABELS:
        raise ValueError("Unexpected activity readout")
    if raw["version"] != VERSION:
        raise ValueError("Incompatible activity readout version")
    return tuple(map(np.asarray, raw["tokens"])), np.asarray(raw["report"]), np.asarray(raw["action"])


def activate(raw):
    """Exclusive token labels, independent boundary flags."""
    import numpy as np

    n = len(LABELS)
    head = raw[:, :n]
    exp = np.exp(head - head.max(axis=1, keepdims=True))
    return np.hstack((exp / exp.sum(axis=1, keepdims=True),
                      1 / (1 + np.exp(-raw[:, n:].clip(-60, 60)))))


def token_scores(states, weights):
    import numpy as np

    w, v = weights
    return activate(np.maximum(0, states @ w[:-1] + w[-1]) @ v[:-1] + v[-1])


def action_context(tokens, logits):
    """Context of the strongest action, including its two immediate neighbors."""
    import numpy as np

    membership, starts, _ = np.split(logits[:, 1:], 3, axis=1)
    predicate = membership[:, 2:] + starts[:, 2:]
    return tokens[np.argmax(predicate.max(axis=1))]


def scores(data):
    offsets, tokens, summary = data
    weights, gate, local = _weights()
    logits = token_scores(tokens, weights)
    whole = float(summary @ gate[:-1] + gate[-1])
    predicate = action_context(tokens, logits)
    actual = float(predicate @ local[:-1] + local[-1])
    score = min(whole, actual) if math.isfinite(whole) and math.isfinite(actual) else -math.inf
    return offsets, logits, score


def decode(text, offsets, logits, strength=4.0, cost=0.42, cutoff=0.65):
    """Select one contiguous, independently supported span per role or abstain."""
    import numpy as np

    if not np.isfinite(logits).all():
        return None
    roles, begin, end = np.split(logits[:, 1:], 3, axis=1)
    starts, stops = np.asarray(offsets).T
    valid = (stops[None, :] > starts[:, None]) & (stops[None, :] - starts[:, None] <= 60)
    for i, (left, right) in enumerate(offsets):
        for pos, edge in ((left, valid[i, :]), (right, valid[:, i])):
            if 0 < pos < len(text) and all(c.isascii() and c.isalnum() for c in text[pos - 1:pos + 1]):
                edge[:] = False
    # Score every possible interval using prefix sums of membership plus the two
    # boundary scores. An overlap, missing role or split statement is not repaired.
    totals = np.vstack((np.zeros(roles.shape[1]), np.cumsum(roles - cost, axis=0)))
    values = totals[None, 1:] - totals[:-1, None] + strength * (begin[:, None] + end[None, :])
    values[~valid] = -np.inf
    action = 2 + int(values[:, :, 2:].max(axis=(0, 1)).argmax())
    proposal = {"mode": MODES[action - 2]}
    for role, key in ((0, "purpose"), (1, "value"), (action, "action")):
        mat = values[:, :, role]
        i, j = np.unravel_index(mat.argmax(), mat.shape)
        if mat[i, j] < cutoff * (2 * strength + j - i + 1):
            return None
        proposal[key] = text[starts[i]:stops[j]]
    return proposal if report_spans(text, proposal) else None


def infer(provider, text):
    if not enabled(provider):
        return None
    if data := features(provider, text):
        offsets, logits, score = scores(data)
        # Both whole-message and predicate support are required. These are
        # ridge scores calibrated on synthetic development data, not probabilities.
        if score >= 0.65:
            return decode(text, offsets, logits)
    return None
