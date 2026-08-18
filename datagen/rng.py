"""Deterministic RNG helpers. Every module gets its own named child stream,
so adding a new consumer never shifts the numbers of existing ones."""

import math
import random


def child(seed, name):
    # random.Random seeded with str uses sha512 -> stable across platforms/runs
    return random.Random(f"{seed}:{name}")


def wpick(rng, weights):
    """Pick a key from {key: weight}."""
    items = list(weights.items())
    total = sum(w for _, w in items)
    x = rng.random() * total
    acc = 0.0
    for k, w in items:
        acc += w
        if x <= acc:
            return k
    return items[-1][0]


def lognorm(rng, median, sigma, lo=None, hi=None):
    v = median * math.exp(rng.gauss(0.0, sigma))
    if lo is not None:
        v = max(lo, v)
    if hi is not None:
        v = min(hi, v)
    return v


def norm_clip(rng, mean, sd, lo, hi):
    v = rng.gauss(mean, sd)
    return max(lo, min(hi, v))


def maybe(rng, p):
    return rng.random() < p
