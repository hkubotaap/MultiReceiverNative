# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Use a separate demodulator only on explicitly selected frequencies."""
import threading


def frequency_indices(frequencies, center_hz, num_channels, spacing_hz):
    from core.rf.channel_plan import channel_frequency_offsets
    offsets = channel_frequency_offsets(center_hz, spacing_hz, num_channels)
    result = []
    for frequency in frequencies:
        nearest = min(range(num_channels), key=lambda i: abs(frequency - center_hz - offsets[i])) if num_channels else -1
        if nearest >= 0 and abs(frequency - center_hz - offsets[nearest]) < spacing_hz * 1e-6:
            result.append(nearest)
    return tuple(sorted(set(result)))


class SelectedChannelDsp:
    """ChannelDsp interface with one alternate bank for selected channels.

    The primary bank does no work on those channels. All configuration and
    processing share a lock, including live band remapping and diagnostic rings.
    """
    def __init__(self, primary, alternate_factory, frequencies, center_hz, num_channels, spacing_hz):
        self._lock = threading.RLock()
        self.primary, self.factory = primary, alternate_factory
        self.frequencies, self.spacing = tuple(frequencies), spacing_hz
        self.channels, self.sps, self.interp = primary.channels, primary.sps, primary.interp
        self.enabled = [True]*self.channels
        self.lookback_samples = self.iq_lookback_samples = 0
        self.threshold = None
        self.alternate, self.indices, self.mapping = None, (), {}
        self.remap(center_hz, num_channels)

    @property
    def threads(self):
        return self.primary.threads + (self.alternate.threads if self.alternate is not None else 0)

    def remap(self, center_hz, num_channels):
        if not 1 <= num_channels <= self.channels:
            raise ValueError("Channel raster exceeds the allocated demodulators")
        indices = frequency_indices(self.frequencies, center_hz, num_channels, self.spacing)
        with self._lock:
            if indices == self.indices:
                return
            alternate = self.factory(len(indices)) if indices else None
            try:
                if alternate is not None:
                    alternate.set_lookback(self.lookback_samples)
                    alternate.set_iq_lookback(self.iq_lookback_samples)
                    if self.threshold is not None:
                        alternate.set_threshold(self.threshold)
                    for local, index in enumerate(indices):
                        alternate.set_enabled(local, self.enabled[index])
            except Exception:
                alternate.close()
                raise
            previous = self.alternate
            self.alternate, self.indices = alternate, indices
            self.mapping = {index:local for local,index in enumerate(indices)}
            for index, enabled in enumerate(self.enabled):
                self.primary.set_enabled(index, enabled and index not in self.mapping)
            if previous is not None:
                previous.close()

    def process(self, inputs, n=None):
        with self._lock:
            out = self.primary.process(inputs, n)
            if self.alternate is not None:
                selected = self.alternate.process([inputs[index] for index in self.indices], n)
                for index, data in zip(self.indices, selected):
                    out[index] = data
            return out

    def set_enabled(self, index, enabled):
        with self._lock:
            self.enabled[index] = bool(enabled)
            self.primary.set_enabled(index, bool(enabled) and index not in self.mapping)
            if index in self.mapping:
                self.alternate.set_enabled(self.mapping[index], enabled)

    def set_threshold(self, threshold):
        with self._lock:
            self.threshold = threshold
            self.primary.set_threshold(threshold)
            if self.alternate is not None:
                self.alternate.set_threshold(threshold)

    def powers(self):
        with self._lock:
            out = self.primary.powers()
            if self.alternate is not None:
                out[list(self.indices)] = self.alternate.powers()
            return out

    def set_lookback(self, samples):
        with self._lock:
            self.primary.set_lookback(samples)
            if self.alternate is not None:
                self.alternate.set_lookback(samples)
            self.lookback_samples = samples

    def set_iq_lookback(self, samples):
        with self._lock:
            self.primary.set_iq_lookback(samples)
            if self.alternate is not None:
                self.alternate.set_iq_lookback(samples)
            self.iq_lookback_samples = samples

    def lookback(self, index):
        with self._lock:
            if index in self.mapping:
                return self.alternate.lookback(self.mapping[index])
            return self.primary.lookback(index)

    def lookback_tail(self, index, samples):
        with self._lock:
            if index in self.mapping:
                return self.alternate.lookback_tail(self.mapping[index], samples)
            return self.primary.lookback_tail(index, samples)

    def backlogs(self):
        with self._lock:
            out = self.primary.backlogs()
            if self.alternate is not None:
                out[list(self.indices)] = self.alternate.backlogs()
            return out

    def pending(self, index):
        with self._lock:
            if index in self.mapping:
                return self.alternate.pending(self.mapping[index])
            return self.primary.pending(index)

    def iq_lookback(self, index):
        with self._lock:
            if index in self.mapping:
                return self.alternate.iq_lookback(self.mapping[index])
            return self.primary.iq_lookback(index)

    def close(self):
        with self._lock:
            self.primary.close()
            if self.alternate is not None:
                self.alternate.close()
