# Copyright (C) 2026 RALCWI test codec contributors
# SPDX-License-Identifier: GPL-3.0-only
# See LICENSE and NOTICE.md at the project root.

"""Counter-based random numbers shared bit for bit by the Python reference and the C port.

Value number n of a stream is splitmix64(seed + (n+1)*GOLDEN). uniform() takes one value per number
(53 bits -> [0, 1)); normal() takes two (Box-Muller, cosine branch only). Vectorised over the counter, so
the reference stays fast; the C port computes the same integers and the same libm formulas.
"""
import numpy as np

GOLDEN = np.uint64(0x9E3779B97F4A7C15)
_M1 = np.uint64(0xBF58476D1CE4E5B9)
_M2 = np.uint64(0x94D049BB133111EB)
_TWO_PI = 2*np.pi


def splitmix64(seed, counters):
    with np.errstate(over="ignore"):
        z = np.uint64(seed)+(counters.astype(np.uint64)+np.uint64(1))*GOLDEN
        z = (z ^ (z >> np.uint64(30)))*_M1
        z = (z ^ (z >> np.uint64(27)))*_M2
    return z ^ (z >> np.uint64(31))


def to_unit(z):
    return (z >> np.uint64(11)).astype(np.float64)*(1.0/9007199254740992.0)


class Rng:
    def __init__(self, seed=0):
        self.seed = int(seed) & 0xFFFFFFFFFFFFFFFF
        self.counter = 0

    def _take(self, count):
        counters = np.arange(self.counter, self.counter+count, dtype=np.uint64)
        self.counter += count
        return to_unit(splitmix64(self.seed, counters))

    def uniform(self, low, high, count):
        return low+(high-low)*self._take(count)

    def normal(self, shape):
        count = int(np.prod(shape))
        u = self._take(2*count).reshape(count, 2)
        return (np.sqrt(-2.0*np.log(1.0-u[:, 0]))*np.cos(_TWO_PI*u[:, 1])).reshape(shape)
