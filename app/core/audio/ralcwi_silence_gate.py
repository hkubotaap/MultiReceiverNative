# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Silence gate for the neural RALCWI decoders: idle and silent slots stay silent.

The neural vocoders were trained on speech; fed the radio's idle packet (level 30, 31, 30, 3 in the radio's slot
convention = silent in all four slots) they still render a 12.5 Hz buzz: slots 0 and 1 at rms 150-780 (-47 to -33 dBFS),
slots 2 and 3 near 20-40, the same for v2, v3, v4 and v5L (measured 2026-11-19 on a real call's idle tail). Heard as a
tick every 80 ms after each phrase and between calls' packets.

A slot is silent when its level, with the radio's slot-3 mask (XOR 28, core.audio.ralcwi_slot_rules) removed, is 30 or
31 (the codec's silent codes). A silent slot is muted only when the slot before it in time was silent too, so the first
silent slot after speech keeps the network's decay; the mute fades in and out over FADE samples so it never clicks.
A lost or check-failed packet (payload None) is muted only inside a silent run and otherwise passes unchanged."""
import numpy as np

from core.audio.ralcwi_slot_rules import LEVEL_MASKS

SLOT = 160
FADE = 40            # 5 ms at 8 kHz
SILENT_FROM = 30


class SilenceGate:
    def __init__(self, model, floor=0.0, fade=FADE):
        self.model = model
        self.floor = float(floor)          # gain of a muted slot (0 = digital silence)
        self.fade = int(fade)
        self.positions = []
        weights = np.asarray(model.level_weights)
        levels = np.asarray(model.level_positions)
        for s in range(4):
            bits = {int(np.log2(int(w))): int(levels[k, s]) for k, w in enumerate(weights)}
            self.positions.append([bits[b] for b in range(5)])
        self.previous_silent = False
        self.last = 1.0                    # gain at the end of the previous slot (1 = pass, 0 = muted)

    def silent_slots(self, payload):
        bits = self.model.bits(payload)
        out = []
        for s in range(4):
            level = sum(int(bits[p]) << b for b, p in enumerate(self.positions[s])) ^ LEVEL_MASKS[s]
            out.append(level >= SILENT_FROM)
        return out

    def apply(self, pcm, payload):
        """pcm: int16 samples for this packet (a multiple of 160); returns the gated copy."""
        if len(pcm) != 4*SLOT:
            self.previous_silent = False
            self.last = 1.0
            return pcm
        # A lost / check-failed packet inside a silent run stays silent (its content is unknown, the run just before it was silent).
        silent = [True]*4 if payload is None and self.previous_silent else None
        if payload is None and silent is None:
            self.previous_silent = False
            self.last = 1.0
            return pcm
        silent = silent or self.silent_slots(payload)
        gain = np.ones(len(pcm))
        for s in range(4):
            mute = silent[s] and self.previous_silent
            target = self.floor if mute else 1.0
            start = self.last
            ramp = np.full(SLOT, target)
            if start != target:
                ramp[:self.fade] = np.linspace(start, target, self.fade+2)[1:-1]
            gain[s*SLOT:(s+1)*SLOT] = ramp
            self.last = target
            self.previous_silent = silent[s]
        return np.rint(pcm*gain).astype(np.int16)


# ---- packet ripple --------------------------------------------------------------------------------------------------
# Measured 2026-11-19 on 16 real calls (270 fully active packets each) for the neural vocoders v2 and v5L: the output of
# every 80 ms packet starts with a notch (5 ms bins 2-5 = 10-30 ms in, about -10 dB), then sits +5 dB above the packet
# mean. Level codes and the codebook decoder show no such pattern, the radio's own audio has 12.5 Hz envelope modulation
# of 0.03 share, the neural outputs 0.24-0.27 (source 0.06): heard as an attack on every packet inside speech.
# The profile is the mean of both models (dB relative to the packet mean, 16 bins of 5 ms); it is applied inverted at
# weight 0.7 and clipped to a gain of 0.4-4. Out of sample (calls not used for the profile): share 0.235 -> 0.159 (v2),
# 0.266 -> 0.137 (v5L). Only fully active packets (all slot levels < 24) are corrected, as in the measurement.
RIPPLE_DB = (-1.77, -4.66, -10.09, -10.31, -10.07, -7.1, -1.42, 5.43, 4.0, 6.53, 4.79, 6.37, 5.81, 5.92, 3.21, 3.38)
RIPPLE_WEIGHT = 0.7
RIPPLE_ACTIVE_BELOW = 24


class PacketRipple:
    def __init__(self, model, weight=RIPPLE_WEIGHT):
        self.gate = SilenceGate(model)          # only for its level reading
        profile = np.asarray(RIPPLE_DB)
        gain = np.clip(10**(-(profile-profile.mean())*weight/20), 0.4, 4.0)
        centers = (np.arange(len(gain))+.5)*(4*SLOT/len(gain))
        t = np.arange(4*SLOT)
        self.curve = np.interp(t, np.r_[centers-4*SLOT, centers, centers+4*SLOT], np.r_[gain, gain, gain])

    def active(self, payload):
        bits = self.gate.model.bits(payload)
        for s in range(4):
            level = sum(int(bits[p]) << b for b, p in enumerate(self.gate.positions[s])) ^ LEVEL_MASKS[s]
            if level >= RIPPLE_ACTIVE_BELOW:
                return False
        return True

    def apply(self, pcm, payload):
        if payload is None or len(pcm) != 4*SLOT or not self.active(payload):
            return pcm
        return np.rint(np.clip(pcm*self.curve, -32768, 32767)).astype(np.int16)
