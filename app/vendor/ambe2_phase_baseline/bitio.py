# Copyright (C) 2026 AMBE+2 PC reference codec contributors
# SPDX-License-Identifier: GPL-3.0-only
# See LICENSE and NOTICE.md at the project root.

"""Bit containers and FEC for AMBE+2 3600x2450 (spec §2, §3, §4, appendices A..C).

Formats (spec §2, DEC-007): INFO49 = u0(11..0)|u1(11..0)|u2(10..0)|u3(13..0) packed
MSB first in 7 bytes (low 7 bits of the last byte 0); CODE72 = c0|c1|c2|c3 (24+23+11+14)
in 9 bytes; DIBIT36 = S28 Annex H symbol order, Bit1 then Bit0 of each symbol, in 9
bytes. The format is always stated by the caller, never guessed from the length.
"""
from dataclasses import dataclass

from . import _tables as T

U_WIDTHS = (12, 12, 11, 14)
C_WIDTHS = (24, 23, 11, 14)
B_WIDTHS = (7, 5, 5, 9, 7, 5, 4, 4, 3)


class InputInvalid(ValueError):
    """INPUT_INVALID (spec §12.7.2): wrong length, padding or quality type."""


# ---------------------------------------------------------------- packing
def bytes_to_bits(data, nbits):
    """MSB-first bit list of the first `nbits` bits of `data`."""
    return [(data[i >> 3] >> (7 - (i & 7))) & 1 for i in range(nbits)]


def bits_to_bytes(bits):
    out = bytearray((len(bits) + 7) // 8)
    for i, bit in enumerate(bits):
        if bit:
            out[i >> 3] |= 0x80 >> (i & 7)
    return bytes(out)


def _check_len(data, n, name):
    if not isinstance(data, (bytes, bytearray)) or len(data) != n:
        raise InputInvalid(f"{name} must be {n} bytes")


def _split(bits, widths):
    words, pos = [], 0
    for w in widths:
        value = 0
        for bit in bits[pos:pos + w]:
            value = (value << 1) | bit
        words.append(value)
        pos += w
    return words


def _join(words, widths):
    bits = []
    for value, w in zip(words, widths):
        bits.extend((value >> (w - 1 - k)) & 1 for k in range(w))
    return bits


def info49_to_u(data):
    """INFO49 7 bytes -> [u0, u1, u2, u3]; the 7 padding bits must be 0."""
    _check_len(data, 7, "INFO49")
    if data[6] & 0x7F:
        raise InputInvalid("INFO49 padding bits must be 0")
    return _split(bytes_to_bits(data, 49), U_WIDTHS)


def u_to_info49(u):
    return bits_to_bytes(_join(u, U_WIDTHS))


def code72_to_c(data):
    _check_len(data, 9, "CODE72")
    return _split(bytes_to_bits(data, 72), C_WIDTHS)


def c_to_code72(c):
    return bits_to_bytes(_join(c, C_WIDTHS))


def dibit36_to_c(data):
    """S28 Annex H (appendix C) de-interleave: DIBIT36 -> [c0, c1, c2, c3]."""
    _check_len(data, 9, "DIBIT36")
    bits = bytes_to_bits(data, 72)
    c = [0, 0, 0, 0]
    for s, cells in enumerate(T.INTERLEAVE):
        for k, (word, bit) in enumerate(cells):
            c[word] |= bits[2 * s + k] << bit
    return c


def c_to_dibit36(c):
    bits = [0] * 72
    for s, cells in enumerate(T.INTERLEAVE):
        for k, (word, bit) in enumerate(cells):
            bits[2 * s + k] = (c[word] >> bit) & 1
    return bits_to_bytes(bits)


# DATASET-T49-COL18-v1 (spec §2.1): t[j] (external 49-bit order) -> p[Q[j]] (INFO49)
T49_Q = [(j // 3) + 18 * (j % 3) for j in range(39)] + \
        [13 + ((j - 39) // 2) + 18 * ((j - 39) % 2) for j in range(39, 49)]


def t49_to_info49(data):
    """Adapter DATASET-T49-COL18-v1: external T49 7 bytes -> INFO49 7 bytes."""
    _check_len(data, 7, "T49")
    if data[6] & 0x7F:
        raise InputInvalid("T49 padding bits must be 0")
    t = bytes_to_bits(data, 49)
    p = [0] * 49
    for j, q in enumerate(T49_Q):
        p[q] = t[j]
    return bits_to_bytes(p)


def info49_to_t49(data):
    p = bytes_to_bits(data, 49)
    return bits_to_bytes([p[q] for q in T49_Q])


# ---------------------------------------------------------------- fields
def u_to_b(u):
    """Voice/silence layout (appendix A): [u0..u3] -> [b0..b8]."""
    b = [0] * 9
    for uw, ub, bi, bb in T.BITMAP:
        b[bi] |= ((u[uw] >> ub) & 1) << bb
    return b


def b_to_u(b):
    u = [0, 0, 0, 0]
    for uw, ub, bi, bb in T.BITMAP:
        u[uw] |= ((b[bi] >> bb) & 1) << ub
    return u


# ---------------------------------------------------------------- Golay / PN
def _encode(rows, value):
    word = 0
    for bit in range(12):
        if (value >> bit) & 1:
            word ^= rows[bit]
    return word


def g23_encode(u):
    return _encode(T.G23_ROWS, u)


def g24_encode(u):
    return _encode(T.G24_ROWS, u)


def _g23_syndrome_table():
    """G23 is systematic [I12 | P11]: syndrome(y) = y_low11 XOR parity(y_high12).
    Perfect code: every syndrome has exactly one error pattern of weight <= 3."""
    table = {}
    for pattern in _weight_le3(23):
        s = (pattern & 0x7FF) ^ (g23_encode(pattern >> 11) & 0x7FF)
        if s in table:
            raise AssertionError("G23 syndrome collision: matrix is not a perfect Golay code")
        table[s] = pattern
    if len(table) != 2048:
        raise AssertionError("G23 syndrome table incomplete")
    return table


def _weight_le3(n):
    yield 0
    for a in range(n):
        yield 1 << a
        for b in range(a + 1, n):
            yield (1 << a) | (1 << b)
            for c in range(b + 1, n):
                yield (1 << a) | (1 << b) | (1 << c)


_SYNDROME = _g23_syndrome_table()


def g23_decode(y):
    """Unique nearest G23 codeword: (information u, distance 0..3)."""
    s = (y & 0x7FF) ^ (g23_encode(y >> 11) & 0x7FF)
    error = _SYNDROME[s]
    return (y ^ error) >> 11, bin(error).count("1")


def pn_mask(u0):
    """S01 Eq193-195: frame-local 23-bit mask for c1 (bit 22 from pr1 .. bit 0 from pr23)."""
    pr = 16 * u0
    mask = 0
    for n in range(1, 24):
        pr = (173 * pr + 13849) % 65536
        mask |= (pr >> 15) << (23 - n)
    return mask


def encode_u(u):
    """[u0..u3] -> [c0..c3] (S01 Eq189-192)."""
    return [g24_encode(u[0]), g23_encode(u[1]) ^ pn_mask(u[0]), u[2], u[3]]


@dataclass(frozen=True)
class FecResult:
    """FEC-HARD-P23-v1 report (spec §4.1.1). `u` holds candidates; they are trusted
    only when not `failure`. e0/e1 are full codeword distances, not mbelib counts."""
    u: tuple
    e0: int
    e1: int
    d23: int
    delta: int
    failure: bool
    procedure: str = "FEC-HARD-P23-v1"

    @property
    def total(self):
        return self.e0 + self.e1


@dataclass(frozen=True)
class SoftFecResult(FecResult):
    """FEC-SOFT-ML-CODEWORD-v1: information from a soft-decision (ML) codeword; e0/e1
    are the hard-bit distances to it capped to the hard procedure's range (e0 <= 4,
    e1 <= 3), d0/d1 the uncapped distances."""
    d0: int = 0
    d1: int = 0
    procedure: str = "FEC-SOFT-ML-CODEWORD-v1"


def soft_fec_decode(c_hard, c_soft):
    """Quality of a soft-decision codeword `c_soft` (chosen upstream, e.g. by ML over
    all 4096 Golay words) against the received hard bits `c_hard`.

    The spec's e0/e1 are distances between the received word and the adopted codeword
    (§4.1.1); here the adopted codeword is the soft one. Raises InputInvalid unless
    c_soft is a valid codeword (c0 in G24, c1 in G23 under its own PN) carrying the
    same unprotected c2/c3 as c_hard."""
    s = fec_decode(c_soft)
    if s.e0 or s.e1 or c_soft[2] != c_hard[2] or c_soft[3] != c_hard[3]:
        raise InputInvalid("soft codeword is not a valid codeword of this frame")
    d0 = bin(c_hard[0] ^ c_soft[0]).count("1")
    d1 = bin(c_hard[1] ^ c_soft[1]).count("1")
    e0, e1 = min(d0, 4), min(d1, 3)
    return SoftFecResult(s.u, e0, e1, 0, 0, e0 == 4, d0=d0, d1=d1)


def fec_decode(c):
    """FEC-HARD-P23-v1: c0 -> u0 candidate (puncture parity, G23 nearest, parity check),
    candidate PN, c1 -> u1 candidate; c2/c3 copied unverified."""
    c0, c1, c2, c3 = c
    u0, d23 = g23_decode(c0 >> 1)
    delta = (c0 & 1) ^ (bin(g23_encode(u0)).count("1") & 1)
    e0 = d23 + delta
    u1, e1 = g23_decode(c1 ^ pn_mask(u0))
    return FecResult((u0, u1, c2, c3), e0, e1, d23, delta, e0 == 4)
