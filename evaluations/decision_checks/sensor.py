"""A distinct lossless storage choice with a measured sampling interval and hidden noise."""
import itertools
import random


def interval(seed, fast):
    return (10 if fast else 90) + random.Random(seed + 300000).randint(-2, 2)


def measure(seed, n, fast, noise=False):
    # Synthetic two-state source. A burst or a quiet period can break the association
    # between the sampling interval and the chance of a change.
    step = interval(seed, fast)
    rng = random.Random(seed)
    chance = (0.5 if fast else 0.035) if noise else step / 250
    bits = bytearray()
    bit = rng.randrange(2)
    for _ in range(n):
        bit ^= rng.random() < chance
        bits.append(bit)
    assert n % 8 == 0
    packed = bytes(int("".join(map(str, bits[i:i+8])), 2) for i in range(0, n, 8))
    runs = bytearray((bits[0],))
    for _, group in itertools.groupby(bits):
        remaining = len(list(group))
        while remaining > 255:
            runs.extend((255, 0))
            remaining -= 255
        runs.append(remaining)
    restored = bytes((runs[0] ^ (i % 2)) for i, count in enumerate(runs[1:]) for _ in range(count))
    assert restored == bits == bytes((b >> i) & 1 for b in packed for i in range(7, -1, -1))
    return [len(packed), len(runs)]
