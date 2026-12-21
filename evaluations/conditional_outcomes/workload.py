"""A measurable decision. Choose a lossless layout before inspecting a new packet."""
import random
import re
import zlib


def packet(seed, columns):
    """Correlated neighboring values in one dimension, plus independent noise."""
    rng = random.Random(seed)
    width = 128
    signal = bytearray()
    for _ in range(width):
        value = rng.randrange(256)
        for _ in range(width):
            if rng.random() < .12:
                value = rng.randrange(256)
            signal.append(value if rng.random() > .08 else rng.randrange(256))
    raw = bytes(signal)
    return transpose(raw) if columns else raw


def transpose(data):
    return b"".join(data[i::128] for i in range(128))


def measure(data, level=6):
    sizes = []
    for payload in (data, transpose(data)):
        compressed = zlib.compress(payload, level)
        assert zlib.decompress(compressed) == payload
        sizes.append(len(compressed))
    return sizes


def advice(context, condition):
    """One fixed reader of both tool versions. No fixture IDs or payloads here."""
    related = [line for line in context.splitlines() if f'"{condition}"' in line]
    settings = {m.group(1) for line in related if (m := re.search(r" · (S[0-9]+) ", line))}
    if len(settings) == 1:
        label, = settings
        if f"{label}: recurring benefit" in context:
            return 1
        if f"{label}: recurring cost" in context:
            return 0
        return None
    if "Similar benefits across independent choices" in context:
        return 1
    if "Similar downsides across independent choices" in context:
        return 0
    return None


def raw(context, terms):
    """A stronger control that already knows the aliases and can reconstruct outcomes from original lines."""
    signs = set()
    for line in context.splitlines():
        if not any(t in line for t in terms):
            continue
        if match := re.search(r"· (benefit|cost) after choice (\d+)", line):
            signs.add((int(match.group(2)), match.group(1)))
    if len(signs) < 2 or len({s for _, s in signs}) != 1:
        return None
    return int(next(iter(signs))[1] == "benefit")
