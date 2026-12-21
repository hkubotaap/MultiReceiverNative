# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Opening and configuring the SDR source (RTL-SDR and HackRF).

core.rf.sdr_device talks to the radio (sdrio.dll: librtlsdr / libhackrf, a sample ring filled
by the USB thread); RingSource is the flowgraph block that reads that ring. The backend, the
RF server and the scope all open the radio through open_source, so a tool that configures the
device differently from the backend cannot happen: the driver-aware defaults, the capability
fallbacks and above all the sample-rate checks live here once.
"""
from __future__ import annotations

import sys

import numpy as np
from core.rf.gr_compat import gr

from core.pipeline import stall_probe
from core.rf import sdr_device, sdr_overflow
from core.rf.hackrf_gain import HackRFGains

# Samples the block waits for before it hands a chunk on (~4 ms at 2 MS/s), and the longest
# it waits for them: a stalled radio shows up as no output, not as a blocked scheduler.
READ_MIN_SAMPLES = 8192
READ_TIMEOUT_MS = 100
# RX port names a profile may name (the names SoapySDR listed, which older profiles carry);
# they select nothing on these two radios.
KNOWN_ANTENNAS = {"rtlsdr": ("RX",), "hackrf": ("TX/RX", "RX")}


class RingSource(gr.sync_block):
    """complex64 out of an sdr_device.Device's ring."""

    def __init__(self, device):
        gr.sync_block.__init__(self, name="sdr_ring_source", in_sig=None, out_sig=[np.complex64])
        self.device = device
        self.failure = None

    def start(self):
        self.device.start()
        return True

    def stop(self):
        self.device.stop()
        return True

    def work(self, input_items, output_items):
        out = output_items[0]
        count = self.device.read(out, min(len(out), READ_MIN_SAMPLES), READ_TIMEOUT_MS)
        if stall_probe.ENABLED:             # 処理状況モニタ: how far behind the ring is, and the overflows so far
            stats = self.device.stats()
            stall_probe.note_max("sdr_ring_ms", 1000.0 * stats["waiting"] / max(self.device.sample_rate, 1.0))
            stall_probe.note_max("sdr_overflows", stats["overflows"])
        if count < 0:
            if self.failure is None:
                self.failure = self.device.failure()
                if self.failure:
                    print(f"SDR stopped: {self.failure}", file=sys.stderr, flush=True)
            return -1                      # WORK_DONE: the flowgraph ends, the backend exits with the reason
        return count

    def set_frequency(self, channel, hz):
        self.device.set_frequency(hz)


class ConfiguredSource:
    """A device and its flowgraph block plus the runtime setters that depend on what the radio can do."""

    def __init__(self, device, driver, gain_element=""):
        self.device = device
        self.source = RingSource(device)
        self.gain_element = gain_element
        self.is_hackrf = driver == "hackrf"
        self.has_agc = driver == "rtlsdr"          # the RTL-SDR tuner's own AGC; HackRF has none
        self.hackrf_gains = None
        self._gain_value = 0.0
        self._agc = False

    # -- runtime controls ---------------------------------------------------
    def apply_manual_gain(self, channel, gain):
        if self.is_hackrf:
            self.set_hackrf_gains(channel, HackRFGains.from_total(gain))
        else:
            self.device.set_tuner_gain(gain)

    def read_gain(self, channel=0):
        """The tuner's current overall gain in dB, or None if it cannot say (HackRF has none)."""
        if self.is_hackrf:
            return None
        try:
            return self.device.tuner_gain()
        except Exception:
            return None

    def read_hackrf_gains(self, channel=0):
        lna, vga, amp = self.device.hackrf_stages()
        return HackRFGains(lna, vga, amp)

    def set_hackrf_gains(self, channel, gains):
        if not self.is_hackrf:
            raise ValueError("Individual LNA/VGA/AMP controls require HackRF")
        old = self.read_hackrf_gains(channel)
        requested = {"lna": gains.lna, "vga": gains.vga, "amp": 1 if gains.amp else 0}
        previous = {"lna": old.lna, "vga": old.vga, "amp": 1 if old.amp else 0}
        # Apply reductions before increases, with AMP off first / on last.
        order = [name for name in ("amp", "vga", "lna") if requested[name] < previous[name]]
        order += [name for name in ("lna", "vga", "amp") if requested[name] > previous[name]]
        for name in order:
            self.device.set_hackrf_stage(name, requested[name])
        actual = self.read_hackrf_gains(channel)
        self.hackrf_gains = actual
        self._gain_value = actual.total_db
        if actual != gains:
            raise RuntimeError(f"HackRF gain readback differs: requested {gains}, driver reports {actual}")
        return actual

    def set_gain_mode(self, channel, agc):
        if not self.has_agc:
            return
        self._agc = bool(agc)
        self.device.set_gain_mode(agc)
        if not agc:
            self.apply_manual_gain(channel, self._gain_value)

    def set_gain(self, channel, gain):
        self._gain_value = gain
        if self.has_agc and self._agc:
            return
        self.apply_manual_gain(channel, gain)

    def set_bias(self, enabled):
        if not self.device.set_bias(bool(enabled)) and enabled:
            print("Bias tee requested but this device has no bias-tee setting.", file=sys.stderr, flush=True)


def _device_selection(device_args):
    """(serial, index) from the profile's ``device_args`` ("serial=...", "index=N"); other keys are ignored."""
    serial, index = "", 0
    for part in str(device_args or "").split(","):
        key, _, value = part.strip().partition("=")
        key, value = key.strip().lower(), value.strip()
        if key == "serial":
            serial = value
        elif key in ("index", "rtl", "hackrf", "device_id") and value.isdigit():
            index = int(value)
        elif key and key not in ("driver", "type", "label"):
            print(f"Device argument '{part.strip()}' is not used (only serial= and index= select a unit).",
                  file=sys.stderr, flush=True)
    return serial, index


def _buffer_arguments(stream_args):
    """(bytes per USB transfer, transfers in flight) from ``bufflen=..,asyncBuffs=..`` (0 = the library's default)."""
    length = count = 0
    for part in str(stream_args or "").split(","):
        key, _, value = part.strip().partition("=")
        key, value = key.strip().lower(), value.strip()
        if key == "bufflen" and value.isdigit():
            length = int(value)
        elif key in ("asyncbuffs", "async_buffers") and value.isdigit():
            count = int(value)
    return length, count


def open_source(sdr_cfg, lo_offset_hz=0.0) -> ConfiguredSource:
    """Open and fully configure the radio described by ``sdr_cfg``.

    ``lo_offset_hz``: tune that far above ``sdr_cfg.tuned_freq()`` (the caller shifts the band
    back, core.rf.lo_offset).
    """
    driver = sdr_cfg.driver
    if driver not in sdr_device.SUPPORTED_DRIVERS:
        raise ValueError(f"SDR driver '{driver}' is not supported: this receiver drives "
                         f"{' and '.join(sdr_device.SUPPORTED_DRIVERS)} only.")
    serial, index = _device_selection(sdr_cfg.device_args)
    length, count = _buffer_arguments(sdr_cfg.resolved_stream_args())
    try:
        device = sdr_device.Device(driver, serial, index, length, count)
    except sdr_device.SdrError as exc:
        raise RuntimeError(
            f"Cannot open SDR '{sdr_cfg.device_string()}': {exc}. "
            "Check that it is connected, that no other program is using it, "
            "and (if the profile names a serial) that it is the assigned unit."
        ) from exc
    try:
        configured = ConfiguredSource(device, driver, sdr_cfg.gain_element)
        if sdr_cfg.antenna and sdr_cfg.antenna not in KNOWN_ANTENNAS[driver]:
            raise ValueError(f"Antenna {sdr_cfg.antenna!r} is not available on this device. "
                             f"Choose one of: {list(KNOWN_ANTENNAS[driver])}")
        requested = sdr_cfg.sample_rate
        sdr_device.check_sample_rate(driver, requested)
        device.set_sample_rate(requested)
        # Some drivers round instead of refusing. The channelizer geometry is derived from the
        # requested rate, so a silent substitution would mistune every channel.
        actual = device.sample_rate
        if abs(actual - requested) > max(1.0, requested * 1e-6):
            raise ValueError(
                f"Device serves {actual:.0f} Hz, not the requested {requested:.0f} Hz. "
                f"Re-run with --sample-rate {actual:.0f} so the channelizer matches, or pick a rate "
                "the device supports exactly.")
        bandwidth = sdr_cfg.resolved_bandwidth()
        if bandwidth:
            device.set_bandwidth(bandwidth)       # not every radio has a tunable analog filter
        device.set_frequency(sdr_cfg.tuned_freq() + float(lo_offset_hz))
        if sdr_cfg.freq_correction:
            device.set_freq_correction(sdr_cfg.freq_correction)
        configured.set_bias(bool(sdr_cfg.bias_tee))
        if configured.is_hackrf:
            configured.set_hackrf_gains(0, sdr_cfg.resolved_hackrf_gains())
        else:
            configured._gain_value = sdr_cfg.tuner_gain
            configured.set_gain_mode(0, bool(sdr_cfg.agc))
            configured.set_gain(0, sdr_cfg.tuner_gain)
    except Exception:
        device.close()
        raise
    sdr_overflow.use_counter(device.overflow_count)    # for the 処理状況モニタ
    return configured
