# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""ARIB STD-T102 (SCPC / 4値FSK, タクシー無線 etc.) layer 1 on top of the STD-T98 frame code.

T102 uses the same 192-symbol, 2400 baud frame as STD-T98: a 10-symbol frame sync word,
RICH, SACCH and two 144-bit traffic halves. What differs (per the public reference
implementation github.com/symysak/arib, MIT, which itself says parts are estimated from
real signals and may contain errors):

* The whitening LFSR start value (0..511) is not fixed: it differs between makers, so it is
  searched (find_whitening_init). STD-T98's fixed sequence is start value 228.
* RICH: F(2) M(2) O(2) D P over eight sign bits; P = parity of F and M.
* Each traffic half carries either 144 TCH bits (two 72-bit AMBE+2 blocks) or one FACCH1.

Nothing here has been checked against a real T102 signal: the CRC-12 and the FACCH1 layout
come from the reference code only, and the tests prove self-consistency with a synthesizer.
"""
from dataclasses import dataclass, field

import numpy as np

from core.protocol.frame_layout import soft_bit_values
from core.protocol.sacch import SACCH_CODED_ORDER, _bits_to_int
from core.protocol.viterbi import decode as viterbi_decode

FRAME_SYMBOLS = 192
FSW = (-3, 1, -3, 3, -3, -3, 3, 3, -1, 3)       # 0xCDF59
BODY_SYMBOLS = FRAME_SYMBOLS - len(FSW)
INIT_COUNT = 512
T98_INIT = 228                                   # core.protocol.dewhiten's fixed start value

# (information bits, CRC bits, CRC polynomial) of each coded channel.
SACCH_CODE = (26, 6, 0x27)
FACCH1_CODE = (80, 12, 0x80F)


# ------------------------------------------------------------------ whitening
def whitening_signs(init: int) -> np.ndarray:
    """+1/-1 multiplier for each of the 182 body symbols (-1 where the PN bit is 1)."""
    reg = int(init) & 0x1FF
    out = np.empty(BODY_SYMBOLS, dtype=np.int8)
    for index in range(BODY_SYMBOLS):
        out[index] = -1 if reg & 1 else 1
        feedback = (reg ^ (reg >> 4)) & 1
        reg = (reg >> 1) | (feedback << 8)
    return out


WHITENING_TABLE = np.stack([whitening_signs(init) for init in range(INIT_COUNT)])


def dewhiten_soft(symbols, init: int) -> np.ndarray:
    """A 192-symbol frame with its body un-whitened (the sync word is untouched)."""
    out = np.array(symbols, dtype=np.float64)
    if len(out) >= FRAME_SYMBOLS:
        out[len(FSW):FRAME_SYMBOLS] *= WHITENING_TABLE[int(init) & 0x1FF]
    return out


# ----------------------------------------------------------------------- RICH
@dataclass(frozen=True)
class Rich:
    F: int
    M: int
    O: int
    D: int
    P: int
    parity_ok: bool

    @property
    def valid(self) -> bool:
        return self.parity_ok and self.F == 2 and not (self.M == 0 and self.O != 0)

    @property
    def voice(self) -> bool:
        return self.M in (0, 2)

    @property
    def data(self) -> bool:
        return self.M == 1

    @property
    def tch_halves(self) -> tuple[bool, bool]:
        """Whether each traffic half is TCH (else FACCH1); voice frames only."""
        return bool(self.O & 2), bool(self.O & 1)


def decode_rich(rich_soft) -> Rich:
    """RICH from its 16 soft bits (the sign bit of each symbol is the even entry)."""
    values = np.asarray(rich_soft, dtype=np.float64)
    bits = [1 if values[2 * index] < 0 else 0 for index in range(8)]
    value = 0
    for bit in bits:
        value = (value << 1) | bit
    parity = (bits[0] ^ bits[1] ^ bits[2] ^ bits[3])
    return Rich(F=value >> 6, M=(value >> 4) & 3, O=(value >> 2) & 3, D=(value >> 1) & 1, P=value & 1,
                parity_ok=parity == (value & 1))


# ------------------------------------------------------------- channel coding
def crc_bits(bits, width: int, poly: int):
    """CRC register (all ones start, MSB first) of ``bits``, as ``width`` bits MSB first."""
    reg = (1 << width) - 1
    top = 1 << (width - 1)
    mask = (1 << width) - 1
    for bit in bits:
        feedback = (int(bit) ^ (1 if reg & top else 0))
        reg = (reg << 1) & mask
        if feedback:
            reg ^= poly
    return [(reg >> (width - 1 - index)) & 1 for index in range(width)]


def _facch1_coded_order():
    """Received bit index for each of the 192 code bits of FACCH1 (None = punctured)."""
    rows, cols = 9, 16
    received_of_coded = [0] * (rows * cols)
    for k in range(rows * cols):
        received_of_coded[(k % rows) * cols + k // rows] = k
    order, index = [], 0
    for step in range(96):
        order.append(received_of_coded[index])
        index += 1
        if step % 2 == 0:
            order.append(None)          # g2 pattern {0,1}
        else:
            order.append(received_of_coded[index])
            index += 1
    return order


FACCH1_CODED_ORDER = _facch1_coded_order()


def _decode_coded(soft, order, steps, code):
    info, crc_width, poly = code
    values = [0.0 if index is None else float(soft[index]) for index in order]
    decoded, errors = viterbi_decode(values, steps, info + crc_width)
    message = decoded[:info]
    received = decoded[info:info + crc_width]
    return message, errors, crc_bits(message, crc_width, poly) == received


@dataclass(frozen=True)
class Coded:
    bits: tuple
    errors: int
    crc_ok: bool

    @property
    def value(self) -> int:
        return _bits_to_int(list(self.bits)) if self.bits else 0


def decode_sacch(soft) -> Coded:
    bits, errors, ok = _decode_coded(soft, SACCH_CODED_ORDER, 36, SACCH_CODE)
    return Coded(tuple(bits), errors, ok)


def decode_facch1(soft) -> Coded:
    bits, errors, ok = _decode_coded(soft, FACCH1_CODED_ORDER, 96, FACCH1_CODE)
    return Coded(tuple(bits), errors, ok)


# --------------------------------------------------------------- whole frames
@dataclass
class FrameResult:
    init: int
    rich: Rich
    sacch: Coded | None = None
    facch1: list = field(default_factory=list)       # Coded per FACCH1 half
    voice_soft: list = field(default_factory=list)   # 72 soft bits per AMBE+2 block (in time order)

    @property
    def voice_blocks(self):
        """72-bit hard blocks as 9-byte payloads (DIBIT36 order, as core.protocol.tch)."""
        blocks = []
        for soft in self.voice_soft:
            bits = ''.join('1' if value < 0 else '0' for value in soft)
            blocks.append(int(bits, 2).to_bytes(9, 'big'))
        return blocks


def decode_frame(symbols, init: int) -> FrameResult | None:
    """Decode one 192-symbol frame (soft levels around -3/-1/+1/+3) with a known whitening init."""
    if len(symbols) < FRAME_SYMBOLS:
        return None
    body = dewhiten_soft(symbols, init)[len(FSW):FRAME_SYMBOLS]
    bits = soft_bit_values(body)                       # 364 soft bits
    rich = decode_rich(bits[:16])
    result = FrameResult(init=init, rich=rich)
    if not rich.valid:
        return result
    result.sacch = decode_sacch(bits[16:76]) if rich.voice else None
    if rich.voice:
        halves = (bits[76:220], bits[220:364])
        for half, is_tch in zip(halves, rich.tch_halves):
            if is_tch:
                result.voice_soft += [half[:72], half[72:]]
            else:
                result.facch1.append(decode_facch1(half))
    return result


# ------------------------------------------------------- whitening-init search
def score_frame(result: FrameResult | None) -> int:
    """How well a decode agrees with itself: SACCH CRC +1, FACCH1 CRC +4."""
    if result is None or not result.rich.valid:
        return 0
    score = 0
    if result.sacch is not None and result.sacch.crc_ok:
        score += 1
    score += 4 * sum(1 for item in result.facch1 if item.crc_ok)
    return score


def find_whitening_init(frames, decide=8, margin=4):
    """The whitening start value that makes ``frames`` decode, or None.

    ``frames``: soft 192-symbol frames of one call (a voice call gives a SACCH every frame).
    Candidates whose RICH is invalid on most frames are dropped first. The best must reach
    ``decide`` and ``margin`` times the runner-up (the reference's rule), so a handful of
    chance CRC passes on noise do not pick an init.
    """
    frames = list(frames)
    if not frames:
        return None
    scores = {}
    probe = frames[:4]
    for init in range(INIT_COUNT):
        valid = sum(1 for frame in probe if decode_rich(
            soft_bit_values(dewhiten_soft(frame, init)[len(FSW):FRAME_SYMBOLS])[:16]).valid)
        if valid * 2 < len(probe):
            continue
        scores[init] = sum(score_frame(decode_frame(frame, init)) for frame in frames)
    if not scores:
        return None
    ranked = sorted(scores.items(), key=lambda item: -item[1])
    best, best_score = ranked[0]
    runner = ranked[1][1] if len(ranked) > 1 else 0
    if best_score >= decide and best_score >= margin * max(runner, 1):
        return best
    return None


__all__ = ["decode_frame", "find_whitening_init", "decode_rich", "decode_sacch", "decode_facch1",
           "dewhiten_soft", "whitening_signs", "FrameResult", "Rich", "T98_INIT", "FSW", "crc_bits"]
