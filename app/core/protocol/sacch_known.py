# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""SACCH read against the call's own earlier SACCH words ("既知SACCH照合").

A call repeats one or two SACCH messages (UserCode, MakerCode, MsgType ...) over
and over. The 6-bit CRC of a frame that is too noisy for the Viterbi decoder fails,
yet the 60 received bits are still close to the code word of a message the call
already sent. On the 2026-11-13/14 recordings (408,000 traffic frames) the CRC-failed
frames were within 16 of 60 bits of a known word of their call in 78 % / 53 % of the
cases, within 11 in about 53 % / 33 %; 20,000 random 60-bit words never came within 16.

The limit is 11, not 16: a different message of the same call (MsgType, CallStat)
has a code word only ~10-15 bits away, so a frame 12-16 bits from the known word was
the known word in only ~60 % of the cases checked against the live (soft) decode,
against ~98.7 % up to 11 (the rest is the live 6-bit CRC's own false passes).

KnownSacch keeps the words of one call. A word is used for matching only after
its CRC passed CONFIRM_COUNT times: the 6-bit CRC lets ~1/64 noise frames through
and such a word
is seen once. A frame is taken as a known word when its hard bits differ from the
word's code word in at most MAX_DISTANCE places; the result is that word's message
with "CRC_OK": True, "KnownMatch": True and BitErrors = the distance.
"""
from core.protocol.sacch import SACCH_CODED_ORDER, TRELLIS, _sacch_result

CONFIRM_COUNT = 2
MAX_DISTANCE = 11          # of 60 bits (see the docstring)
MAX_WORDS = 8              # per call (calls seen use 1-7)


def _message_bits(sacch):
    """The 32 decoded bits (26 message + 6 CRC as received) of a decode_sacch result."""
    bits = [sacch["F"]]
    for value, width in ((sacch["Wr"], 2), (sacch["MsgType"], 5), (sacch["CallStat"], 2),
                         (sacch["UserCode"], 9), (sacch["MakerCode"], 7)):
        bits += [(value >> shift) & 1 for shift in range(width - 1, -1, -1)]
    return bits + [int(bit) for bit in sacch["CRC_Recv"]]


def encode_sacch_bits(bits32):
    """The 60 transmitted SACCH bits (as a "0"/"1" string) of 32 decoded bits."""
    state, coded = 0, []
    for bit in list(bits32) + [0, 0, 0, 0]:
        state, g1, g2 = TRELLIS[(state, bit)]
        coded += [g1, g2]
    out = [0] * 60
    for position, index in enumerate(SACCH_CODED_ORDER):
        if index is not None:
            out[index] = coded[position]
    return "".join(map(str, out))


class KnownSacch:
    """The CRC-good SACCH words of one call."""

    def __init__(self):
        self.words = {}        # tuple(32 bits) -> [code word as int, times seen CRC-good]
        self.matched = 0

    def clear(self):
        self.words.clear()

    def learn(self, sacch):
        """Note a decode_sacch result; only CRC-good ones count."""
        if not sacch.get("CRC_OK") or sacch.get("KnownMatch"):
            return
        key = tuple(_message_bits(sacch))
        word = self.words.get(key)
        if word is None:
            if len(self.words) >= MAX_WORDS:
                del self.words[next(iter(self.words))]
            self.words[key] = [int(encode_sacch_bits(key), 2), 1]
        else:
            word[1] += 1

    def match(self, sacch_bits):
        """(decode_sacch-like dict, distance) of the nearest confirmed word within
        MAX_DISTANCE of the received 60 hard bits, else None."""
        received = int(sacch_bits, 2)
        best, best_distance = None, MAX_DISTANCE + 1
        for key, (word, seen) in self.words.items():
            if seen < CONFIRM_COUNT:
                continue
            distance = (received ^ word).bit_count()
            if distance < best_distance:
                best, best_distance = key, distance
        if best is None:
            return None
        return _sacch_result(list(best), best_distance), best_distance


def decode_sacch_known(sacch_bits, soft=None, known=None):
    """decode_sacch(), then for a CRC failure the known-word match of ``known``
    (a KnownSacch, or None for plain decode_sacch). A CRC-good result is learnt."""
    from core.protocol.sacch import decode_sacch

    result = decode_sacch(sacch_bits, soft)
    if known is None:
        return result
    if result.get("CRC_OK"):
        known.learn(result)
        return result
    found = known.match(sacch_bits)
    if found is None:
        return result
    matched, _distance = found
    matched["KnownMatch"] = True
    known.matched += 1
    return matched
