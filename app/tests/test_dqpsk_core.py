# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The pi/4-DQPSK burst demodulator in C (native_ui/src/dqpsk_core.c) against dqpsk_rtcm's NumPy version."""
from pathlib import Path

import numpy as np
import pytest

from core.analysis import dqpsk_rtcm as dq

pytestmark = pytest.mark.skipif(dq._core_library() is None, reason="dqpsk_core.dll is missing")

DIBIT_LABEL = {3: 0, 2: 1, 0: 2, 1: 3}      # the inverse of demodulate's label -> dibit [3, 2, 0, 1]


def numpy_only(z):
    saved, dq.USE_NATIVE = dq.USE_NATIVE, False
    try:
        return dq.demodulate(z)
    finally:
        dq.USE_NATIVE = saved


def synthesize(bits, cfo_hz, snr_db, rng, lead=400):
    """Differential pi/4-QPSK at 8 samples/symbol through the root-raised-cosine, with a carrier offset and noise."""
    dibits = bits[0::2] * 2 + bits[1::2]
    steps = np.deg2rad(np.array([-135, -45, 45, 135]))[[DIBIT_LABEL[int(d)] for d in dibits]]
    symbols = np.exp(1j * np.cumsum(steps))
    upsampled = np.zeros(len(symbols) * 8, dtype=complex)
    upsampled[::8] = symbols
    signal = np.convolve(upsampled, dq.RRC)
    signal = np.concatenate([np.zeros(lead), signal, np.zeros(lead)])
    signal = signal * np.exp(2j * np.pi * cfo_hz * np.arange(len(signal)) / dq.FS)
    power = np.mean(np.abs(signal[lead:-lead]) ** 2)
    sigma = np.sqrt(power / 10 ** (snr_db / 10) / 2)
    noise = sigma * (rng.standard_normal(len(signal)) + 1j * rng.standard_normal(len(signal)))
    return (signal + noise).astype(np.complex64)


def test_recorded_bursts_give_the_same_bits_as_numpy():
    root = Path(__file__).resolve().parents[2] / "data" / "dqpsk"
    files = sorted(root.glob("*/channel.cf32")) if root.is_dir() else []
    if not files:
        pytest.skip("no recorded DQPSK channels")
    bursts = []
    original = dq.demodulate

    def capture(z):
        bursts.append(np.array(z, dtype=np.complex64))
    dq.demodulate = capture
    try:
        for path in files:
            samples = np.fromfile(path, np.complex64)
            receiver = dq.BurstReceiver(lambda result: None)
            for start in range(0, len(samples), 4096):
                receiver.feed(samples[start:start + 4096])
            receiver.close()
    finally:
        dq.demodulate = original
    long_bursts = [z for z in bursts if len(z) >= dq.FS * .15]
    assert long_bursts, "the recordings hold no burst long enough"
    for z in long_bursts:
        reference, native = numpy_only(z), dq.demodulate(z)
        assert np.array_equal(reference["bits"], native["bits"])
        assert (native["identities"], native["packets"], native["crc_failures"]) == (
            reference["identities"], reference["packets"], reference["crc_failures"])
        assert native["cfo_hz"] == pytest.approx(reference["cfo_hz"], abs=1e-3)
        assert native["concentration"] == pytest.approx(reference["concentration"], abs=1e-6)
        assert native["phase_rms_deg"] == pytest.approx(reference["phase_rms_deg"], abs=1e-3)


@pytest.mark.parametrize("cfo,snr", [(0.0, 30), (800.0, 25), (-1500.0, 20)])
def test_synthetic_bursts_are_recovered(cfo, snr):
    rng = np.random.default_rng(int(abs(cfo)) + snr)
    sent = rng.integers(0, 2, 2 * 1500).astype(np.uint8)
    z = synthesize(sent, cfo, snr, rng)
    reference, native = numpy_only(z), dq.demodulate(z)
    assert np.array_equal(reference["bits"], native["bits"])
    got = native["bits"].reshape(-1, 2)
    truth = sent.reshape(-1, 2)
    errors = []
    for lag in range(-120, 121):          # the first sampled symbol is arbitrary: align by the best shift
        a, b = max(0, -lag), max(0, lag)
        length = min(len(got) - a, len(truth) - b) - 10
        if length > 1000:
            errors.append(np.mean(np.any(got[a:a + length] != truth[b:b + length], axis=1)))
    assert min(errors) < 0.01, min(errors)
    assert native["cfo_hz"] == pytest.approx(cfo, abs=60)


def test_short_burst_is_declined():
    assert dq.demodulate_native(np.zeros(1000, np.complex64)) is None


# ---- bits -> identities and RTCM3 packets ------------------------------------------------------------------

def parity(value):
    return bin(value).count("1") & 1


def pich_rx(digits, rng, flips=0, bad_crc=False, reserve_ones=False):
    """120 received PICH bits: 9 CSM digits, CRC-6, tail, K=6 code, read back down the 8 x 15 columns."""
    info = [int(b) for d in digits for b in f"{d:04b}"] + [0] * 12
    if reserve_ones:
        info[40] = 1
    crc = 0x3F
    for bit in info:
        feedback = ((crc >> 5) & 1) ^ bit
        crc = ((crc << 1) & 63) ^ (3 if feedback else 0)
    if bad_crc:
        crc ^= 1
    message = info + [int(b) for b in f"{crc:06b}"] + [0] * 6
    state, coded = 0, []
    for bit in message:
        reg = (state << 1) | bit
        coded += [parity(reg & 0x2B), parity(reg & 0x3D)]
        state = reg & 31
    rx = [0] * 120
    for index, value in enumerate(coded):
        rx[(index % 8) * 15 + index // 8] = value
    for position in rng.choice(120, flips, replace=False):
        rx[position] ^= 1
    return rx


def sync_bits(word, width):
    return [(word >> (width - 1 - i)) & 1 for i in range(width)]


def rtcm_frame(rng, size, bad_crc=False):
    payload = bytes(rng.integers(0, 256, size, dtype=np.uint8))
    head = bytes([0xD3, (size >> 8) & 3, size & 255]) + payload
    crc = dq.crc24q(head) ^ (1 if bad_crc else 0)
    return head + crc.to_bytes(3, "big")


def scramble(data, offset=0):
    bits = np.unpackbits(np.frombuffer(data, np.uint8))
    return bits ^ dq.PN9[(231 + offset + np.arange(len(bits))) % 511]


def build_case(rng):
    pieces = [rng.integers(0, 2, int(rng.integers(5, 80))).astype(np.uint8)]
    for _ in range(int(rng.integers(0, 3))):
        digits = [int(d) for d in rng.integers(0, 10, 9)]
        rx = pich_rx(digits, rng, flips=int(rng.choice([0, 0, 0, 1, 4])), bad_crc=bool(rng.integers(0, 4) == 0),
                     reserve_ones=bool(rng.integers(0, 5) == 0))
        pieces += [np.array(sync_bits(0x2F94D06B, 32) + list(rng.integers(0, 2, 40)) + rx, np.uint8),
                   rng.integers(0, 2, int(rng.integers(0, 30))).astype(np.uint8)]
    for _ in range(int(rng.integers(0, 4))):
        frames = b"".join(rtcm_frame(rng, int(rng.integers(0, 200)), bad_crc=bool(rng.integers(0, 4) == 0))
                          for _ in range(int(rng.integers(0, 4))))
        noise = bytes(rng.integers(0, 256, int(rng.integers(0, 10)), dtype=np.uint8))
        payload = scramble(noise + frames)
        if rng.integers(0, 3) == 0:
            payload = payload[:int(rng.integers(0, len(payload) + 1))]
        pieces += [np.array(sync_bits(0x1E56F, 20) + list(rng.integers(0, 2, 20)), np.uint8), payload.astype(np.uint8),
                   rng.integers(0, 2, int(rng.integers(0, 12))).astype(np.uint8)]
    return np.concatenate(pieces).astype(np.uint8)


def test_decode_bits_matches_the_python_version():
    rng = np.random.default_rng(5)
    seen = {"identities": 0, "valid": 0, "packets": 0, "failures": 0}
    for _ in range(300):
        bits = build_case(rng)
        python = dq.decode_bits_python(bits)
        native = dq.decode_bits(bits)
        assert native[0] == python[0] and native[1] == python[1] and native[2] == python[2]
        seen["identities"] += len(python[0])
        seen["valid"] += sum(1 for i in python[0] if i["validated"])
        seen["packets"] += len(python[1])
        seen["failures"] += python[2]
    assert all(seen.values()), seen      # the cases do reach valid PICH, packets and CRC failures


def test_decode_bits_on_noise_and_empty_input():
    rng = np.random.default_rng(6)
    for size in (0, 10, 31, 200, 5000):
        bits = rng.integers(0, 2, size).astype(np.uint8)
        assert dq.decode_bits(bits) == dq.decode_bits_python(bits)


# ---- the burst gate -----------------------------------------------------------------------------------------

import ctypes   # noqa: E402


class _Burst(ctypes.Structure):
    _fields_ = [("sample_offset", ctypes.c_longlong), ("duration_s", ctypes.c_double), ("bit_count", ctypes.c_int),
                ("bits", ctypes.POINTER(ctypes.c_uint8)), ("cfo_hz", ctypes.c_double),
                ("concentration", ctypes.c_double), ("phase_rms_deg", ctypes.c_double),
                ("identity_count", ctypes.c_int), ("identities", ctypes.POINTER(dq._Identity)),
                ("packet_count", ctypes.c_int), ("packets", ctypes.POINTER(ctypes.c_uint8)),
                ("packet_sizes", ctypes.POINTER(ctypes.c_int)), ("crc_failures", ctypes.c_int)]


_BURST_FN = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.POINTER(_Burst))
_ACTIVITY_FN = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_int)


class NativeReceiver:
    """dqr_* as BurstReceiver: collects what the callbacks deliver."""

    def __init__(self):
        self.lib = dq._core_library()
        vp = ctypes.c_void_p
        self.lib.dqr_new.restype = vp
        self.lib.dqr_new.argtypes = [_BURST_FN, _ACTIVITY_FN, vp]
        self.lib.dqr_feed.argtypes = [vp, vp, ctypes.c_int]
        self.lib.dqr_free.argtypes = [vp]
        self.lib.dqr_reset.argtypes = [vp]
        self.lib.dqr_close.argtypes = [vp]
        self.lib.dqr_set_offset.argtypes = [vp, ctypes.c_longlong]
        self.bursts, self.events = [], []
        self._burst = _BURST_FN(self._on_burst)
        self._activity = _ACTIVITY_FN(lambda _context, active: self.events.append(bool(active)))
        self.handle = self.lib.dqr_new(self._burst, self._activity, None)

    def _on_burst(self, _context, burst):
        b = burst.contents
        identities = [{"validated": bool(b.identities[i].validated),
                       "csm": b.identities[i].csm.decode() if b.identities[i].validated else None,
                       "viterbi_errors": b.identities[i].viterbi_errors, "crc6_ok": bool(b.identities[i].crc6_ok),
                       "sync_bit_offset": b.identities[i].sync_bit_offset} for i in range(b.identity_count)]
        packets, at = [], 0
        for i in range(b.packet_count):
            packets.append(bytes(b.packets[at:at + b.packet_sizes[i]]))
            at += b.packet_sizes[i]
        self.bursts.append({"sample_offset": b.sample_offset, "duration_s": b.duration_s,
                            "bits": np.ctypeslib.as_array(b.bits, (b.bit_count,)).copy(), "identities": identities,
                            "packets": packets, "crc_failures": b.crc_failures, "cfo_hz": b.cfo_hz,
                            "concentration": b.concentration, "phase_rms_deg": b.phase_rms_deg})

    def feed(self, samples):
        samples = np.ascontiguousarray(samples, np.complex64)
        self.lib.dqr_feed(self.handle, samples.ctypes.data, len(samples))

    def close(self):
        self.lib.dqr_close(self.handle)
        self.lib.dqr_free(self.handle)


def run_both(samples, chunk):
    python_bursts, python_events = [], []
    python = dq.BurstReceiver(python_bursts.append, lambda active: python_events.append(bool(active)))
    native = NativeReceiver()
    for start in range(0, len(samples), chunk):
        python.feed(samples[start:start + chunk])
        native.feed(samples[start:start + chunk])
    python.close()
    native.close()
    return python_bursts, python_events, native.bursts, native.events


def check_same(python_bursts, python_events, native_bursts, native_events):
    assert native_events == python_events
    assert len(native_bursts) == len(python_bursts)
    for reference, got in zip(python_bursts, native_bursts):
        assert got["sample_offset"] == reference["sample_offset"]
        assert got["duration_s"] == pytest.approx(reference["duration_s"])
        assert np.array_equal(got["bits"], reference["bits"])
        assert got["identities"] == reference["identities"] and got["packets"] == reference["packets"]
        assert got["crc_failures"] == reference["crc_failures"]
        assert got["cfo_hz"] == pytest.approx(reference["cfo_hz"], abs=1e-3)


def test_burst_gate_matches_python_on_recorded_channels():
    root = Path(__file__).resolve().parents[2] / "data" / "dqpsk"
    files = sorted(root.glob("*/channel.cf32")) if root.is_dir() else []
    if not files:
        pytest.skip("no recorded DQPSK channels")
    for path in files:
        samples = np.fromfile(path, np.complex64)
        for chunk in (4096, 1000, 768):       # the gate must not depend on how the input is cut
            python_bursts, python_events, native_bursts, native_events = run_both(samples, chunk)
            check_same(python_bursts, python_events, native_bursts, native_events)
            assert python_bursts, "the recording holds bursts"


def test_burst_gate_on_synthetic_bursts_with_quiet_between():
    rng = np.random.default_rng(9)
    parts = []
    for index in range(3):
        sent = rng.integers(0, 2, 2 * 700).astype(np.uint8)
        quiet = np.zeros(9000, np.complex64)     # plain noise would open the gate too (live: 10 s acquisitions)
        parts += [quiet, synthesize(sent, 300.0 * index, 25, rng)]
    samples = np.concatenate(parts + [np.zeros(9000, np.complex64)])
    python_bursts, python_events, native_bursts, native_events = run_both(samples, 5000)
    check_same(python_bursts, python_events, native_bursts, native_events)
    assert len(python_bursts) == 3
