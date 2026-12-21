# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Per-slot bit masks of the DJ-DP10's RALCWI packets (実機スロット規則).

The four 20 ms slots of a packet the radio sends are not written alike: some field bits are XORed with a fixed mask per
slot. The research model (the code tables, ralcwi_synth, the AI decoders' training inputs) reads all four slots the same
way, so every real packet has been decoded with slot 1's pitch, slot 3's level and voicing and the small pitch offsets of
slots 2 and 3 wrong. Found 2026-11-18 on 16 sends of known speech through a DJ-DP10 (DCR-PTT, tools/ralcwi_*.py):

    pitch idx (7 bits, idx = 4*code + 2*fine1 + fine2)  XOR  slot 0: 0, slot 1: 102, slot 2: 8, slot 3: 9
    level (5 bits)                                      XOR  slot 3: 28 (slots 0-2: 0)
    voicing flag                                        inverted in slot 3 only

Checks: with the masks the radio's pitch agrees with the source's own pitch within 0.04 octave in all four slots (without
them slot 1 is 2.2 octaves off and slots 2 and 3 about 0.2); the radio's idle packet (idx 3, 101, 11, 10) becomes idx 3 in
all four slots; the mean level of the four slots is alike (11.8-11.9, otherwise slot 3 differs); blind listening of the
same packets through a DJ-DP10 went from 1.0 to 3.0-3.5 (the radio's own packets 5.0) once DCR-PTT wrote them this way.
The timbre cells (A, R, Q) show no mask. Other bits (the 85 without known meaning, the 95 check bits) are untouched, the
check bits are recomputed.

to_uniform() turns a packet received from a radio into the research model's convention, so that the code tables and the
decoders see what they were built for. Packets that fail their checks are returned unchanged and stay failed."""
import numpy as np

PITCH_MASKS = (0, 102, 8, 9)
LEVEL_MASKS = (0, 0, 0, 28)
VOICING_FLIPS = (False, False, False, True)


class SlotRules:
    def __init__(self, model):
        self.model = model
        self.pitch = [self._pitch_bits(s) for s in range(4)]
        self.level = [self._level_bits(s) for s in range(4)]
        self.voicing = [int(model.voicing[s]) for s in range(4)]

    def _pitch_bits(self, s):
        """Payload bit position of integer bits 0..6 of slot s's pitch index."""
        m = self.model
        out = {0: int(m.fine2[s]), 1: int(m.fine1[s])}
        for k, w in enumerate(np.asarray(m.pitch_weights)):
            out[2 + int(np.log2(int(w)))] = int(np.asarray(m.pitch_positions)[k, s])
        return [out[b] for b in range(7)]

    def _level_bits(self, s):
        m = self.model
        out = {int(np.log2(int(w))): int(np.asarray(m.level_positions)[k, s]) for k, w in enumerate(np.asarray(m.level_weights))}
        return [out[b] for b in range(5)]

    @staticmethod
    def _flip(bits, positions, mask):
        for b, position in enumerate(positions):
            if (mask >> b) & 1:
                bits[position] ^= 1

    def _convert(self, bits):
        for s in range(4):
            self._flip(bits, self.pitch[s], PITCH_MASKS[s])
            self._flip(bits, self.level[s], LEVEL_MASKS[s])
            if VOICING_FLIPS[s]:
                bits[self.voicing[s]] ^= 1

    def _apply(self, payload):
        m = self.model
        bits = m.bits(payload).copy()
        if not m.check_ok(bits):
            return bytes(payload)
        self._convert(bits)                                      # XOR masks are their own inverse
        try:
            return np.packbits(m.solve(bits)).tobytes()
        except ValueError:                                       # a check over field bits only: cannot happen here
            return bytes(payload)

    def to_uniform(self, payload):
        """Radio convention -> the research model's convention (check bits recomputed)."""
        return self._apply(payload)

    def to_radio(self, payload):
        """The inverse, for tests and for building radio-convention packets from the model's."""
        return self._apply(payload)
