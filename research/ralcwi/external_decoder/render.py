# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Stateful, pitch-only preview PCM. Not compatible RALCWI speech synthesis."""
import numpy as np


class StreamingPitchPreview:
    rate = 44100
    frame_samples = 882
    packet_samples = 3528

    def __init__(self, level_dbfs=-30.):
        if not np.isfinite(level_dbfs) or not -90 <= level_dbfs <= -6:
            raise ValueError("Preview level must be between -90 and -6 dBFS")
        self.level = float(level_dbfs)
        self.phase = 0.
        self.previous_valid = False
        self.next_sample = None

    @staticmethod
    def mask(parameters):
        return (np.asarray(parameters.valid, bool) & np.isfinite(parameters.pitch_hz)
                & (parameters.pitch_hz >= 50) & (parameters.pitch_hz <= 500))

    def render(self, parameters, packet_index, next_contiguous_valid=False):
        valid = self.mask(parameters)
        if len(valid) != 4:
            raise ValueError("A preview packet must contain four 20ms frames")
        start = packet_index*self.packet_samples
        if self.next_sample != start:
            self.phase, self.previous_valid = 0., False
        out = np.zeros(self.packet_samples, float)
        n = np.arange(self.frame_samples)
        ramp = round(.001*self.rate)
        edge = np.sin(np.linspace(0, np.pi/2, ramp))**2
        for i in range(4):
            if not valid[i]:
                self.phase, self.previous_valid = 0., False
                continue
            hz = float(parameters.pitch_hz[i])
            harmonics = np.arange(1, int(4000/hz)+1)
            amplitudes = 1/np.sqrt(harmonics)
            angle = self.phase+2*np.pi*hz*n/self.rate
            block = np.sum(amplitudes[:, None]*np.sin(harmonics[:, None]*angle), axis=0)
            block *= 10**(self.level/20)/np.sqrt(.5*np.sum(amplitudes**2))
            self.phase = float((self.phase+2*np.pi*hz*self.frame_samples/self.rate) % (2*np.pi))
            if not self.previous_valid:
                block[:ramp] *= edge
            following = bool(valid[i+1]) if i < 3 else bool(next_contiguous_valid)
            if not following:
                block[-ramp:] *= edge[::-1]
            out[i*self.frame_samples:(i+1)*self.frame_samples] = block
            self.previous_valid = following
        self.next_sample = start+self.packet_samples
        # Fixed gain and analytical RMS, with no per-packet normalization/AGC.
        pcm = np.rint(np.clip(out, -.98, .98)*32767).astype("<i2")
        return pcm, {"rendered_frames": int(valid.sum()), "muted_frames": int((~valid).sum()),
            "kind": "APPROXIMATE_PITCH_PREVIEW", "assumed_voiced": True,
            "fixed_level_dbfs": self.level, "flat_envelope": True,
            "limited_samples": int(np.count_nonzero(np.abs(out) > .98)),
            "voicing_gain_envelope_decoded": False, "speech_decoder_complete": False}
