# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""DQPSK timing search in C (core/rf/chanbank/dqpsk.c) against the NumPy reference."""
import json
from pathlib import Path

import numpy as np
import pytest

import core.analysis.dqpsk_rtcm as dq
from core.rf import native

pytestmark = pytest.mark.skipif(not native.available(), reason="chanbank library not built")

VECTORS = json.loads((Path(__file__).parent / "fixtures" / "dqpsk_reference_vectors.json").read_text())
# dq.demodulate maps phase steps -135/-45/45/135 deg to dibits 3/2/0/1.
STEP = {0: 45.0, 1: 135.0, 2: -45.0, 3: -135.0}


def _bits(hex_text):
    return [int(b) for b in bin(int(hex_text, 16))[2:].zfill(len(hex_text) * 4)]


def _word(value, width):
    return [(value >> i) & 1 for i in range(width - 1, -1, -1)]


def _burst_bits(rng):
    pich = _bits(VECTORS["pich"]["encoded_120_bits_hex"])
    bits = list(rng.integers(0, 2, 200)) + _word(0x2F94D06B, 32) + list(rng.integers(0, 2, 40)) + pich
    bits += list(rng.integers(0, 2, 64)) + _word(0x1E56F, 20) + list(rng.integers(0, 2, 20))
    payload = []
    for vector in VECTORS["rtcm_packet_vectors"]:
        payload += _bits(vector["rtcm_packet_hex"])
    payload = np.array(payload, dtype=np.uint8) ^ dq.PN9[(231 + np.arange(len(payload))) % 511]
    bits += list(payload) + list(rng.integers(0, 2, 400))
    return bits if len(bits) % 2 == 0 else bits + [0]


def _modulate(bits, rng, cfo_hz=230.0, snr_db=20.0, timing=3.4):
    dibits = np.array(bits).reshape(-1, 2) @ [2, 1]
    phase = np.cumsum(np.deg2rad([STEP[d] for d in dibits]))
    symbols = np.exp(1j * phase)
    sps = dq.FS // dq.BAUD
    up = np.zeros(len(symbols) * sps, dtype=complex)
    up[::sps] = symbols
    z = np.convolve(up, dq.RRC, mode="same")
    z = np.interp(np.arange(len(z)) - timing, np.arange(len(z)), z.real) + \
        1j * np.interp(np.arange(len(z)) - timing, np.arange(len(z)), z.imag)
    z = z * np.exp(2j * np.pi * cfo_hz * np.arange(len(z)) / dq.FS)
    noise = (rng.standard_normal(len(z)) + 1j * rng.standard_normal(len(z))) * np.std(z) * 10 ** (-snr_db / 20)
    quiet = (rng.standard_normal(6000) + 1j * rng.standard_normal(6000)) * 1e-4
    return np.concatenate((quiet, z + noise / np.sqrt(2), quiet)).astype(np.complex64)


def _decode(z, native_search, monkeypatch):
    monkeypatch.setattr(dq, "USE_NATIVE", native_search)
    results = []
    receiver = dq.BurstReceiver(results.append)
    for start in range(0, len(z), 4096):
        receiver.feed(z[start:start + 4096])
    receiver.close()
    return results


def _same(a, b):
    assert len(a) == len(b)
    for x, y in zip(a, b):
        assert np.array_equal(x["bits"], y["bits"])
        assert x["identities"] == y["identities"] and x["packets"] == y["packets"]
        assert x["crc_failures"] == y["crc_failures"]
        assert x["cfo_hz"] == pytest.approx(y["cfo_hz"], abs=1e-9)
        assert x["concentration"] == pytest.approx(y["concentration"], abs=1e-12)


def test_a_real_burst_decodes_identically(monkeypatch):
    rng = np.random.default_rng(4)
    z = _modulate(_burst_bits(rng), rng)
    reference = _decode(z, False, monkeypatch)
    # The burst really decodes: the PICH validates and every RTCM packet passes CRC.
    assert any(identity["validated"] and identity["csm"] == "123456789"
               for result in reference for identity in result["identities"])
    assert sum(len(result["packets"]) for result in reference) == len(VECTORS["rtcm_packet_vectors"])
    _same(_decode(z, True, monkeypatch), reference)


def test_noise_acquisitions_match(monkeypatch):
    rng = np.random.default_rng(9)
    z = ((rng.standard_normal(dq.FS * 12) + 1j * rng.standard_normal(dq.FS * 12)) * 0.05).astype(np.complex64)
    reference = _decode(z, False, monkeypatch)
    assert reference   # noise holds the gate open: 10 s acquisitions
    _same(_decode(z, True, monkeypatch), reference)
