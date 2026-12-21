# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""RALCWI soft-decision correction: soft values from the protocol service, Chase decoding, option routing."""
import numpy as np
import pytest

from core.audio import independent_ralcwi as ir
from core.protocol.frame_layout import pack_soft_bits, unpack_soft_bits
from test_ralcwi_receive import captured, voice_packet  # noqa: F401  (fixture)


@pytest.fixture
def table():
    return ir._table({})


def soft_for(model, payload, weak=(), weak_value=.1, strong=2.5):
    """Soft values agreeing with ``payload``'s bits: ``weak`` positions get a small magnitude."""
    bits = model.bits(payload)
    soft = np.where(bits == 0, strong, -strong)
    for j in weak:
        soft[j] = weak_value if bits[j] == 0 else -weak_value
    return soft


def test_protocol_service_passes_the_ralcwi_payload_soft_values(captured, monkeypatch):
    result = voice_packet(captured, monkeypatch)
    soft = unpack_soft_bits(result.quality["soft_bits"], 288)
    hard = np.unpackbits(np.frombuffer(result.payload, np.uint8))
    np.testing.assert_array_equal((soft < 0).astype(np.uint8), hard)     # same bits, same order, polarity normalized


def test_soft_values_survive_packing():
    values = np.array([3., -1., .5, -2.75, 0., 9.])
    back = unpack_soft_bits(pack_soft_bits(values), 6)
    np.testing.assert_allclose(back[:5], values[:5], atol=1 / 32)
    assert back[5] == pytest.approx(127 / 16)                            # clipped
    assert unpack_soft_bits("zz", 1) is None and unpack_soft_bits("00", 2) is None


def test_chase_repairs_four_errors_on_unreliable_bits_that_hard_decoding_cannot(table):
    model = table.model
    good = model.quiet_payload
    covered = np.flatnonzero(np.asarray(model.matrix).any(0))
    wrong = covered[[5, 40, 90, 150]]
    bits = model.bits(good).copy()
    bits[wrong] ^= 1
    received = np.packbits(bits.astype(np.uint8)).tobytes()
    assert table.correct(received) == (received, 0)                      # beyond 2 bits
    soft = soft_for(model, received, weak=wrong)
    fixed, count = table.correct_soft(received, soft)
    assert fixed == good and count == 4


def test_chase_leaves_hopeless_packets_and_falls_back_without_soft(table):
    model = table.model
    good = model.quiet_payload
    covered = np.flatnonzero(np.asarray(model.matrix).any(0))
    bits = model.bits(good).copy()
    bits[covered[[100, 101, 102, 103, 104, 105]]] ^= 1                  # outside the 8 bits tried on ties
    received = np.packbits(bits.astype(np.uint8)).tobytes()
    strong = soft_for(model, received)                                   # errors are not on unreliable bits
    assert table.correct_soft(received, strong) == (received, 0)
    assert table.correct_soft(good, strong) == (good, 0)
    one = model.bits(good).copy(); one[covered[7]] ^= 1
    single = np.packbits(one.astype(np.uint8)).tobytes()
    assert table.correct_soft(single, np.zeros(10)) == (good, 1)        # malformed soft -> hard correction


def test_option_routes_soft_values_only_when_enabled(table):
    model = table.model
    good = model.quiet_payload
    covered = np.flatnonzero(np.asarray(model.matrix).any(0))
    wrong = covered[[11, 60, 120]]
    bits = model.bits(good).copy(); bits[wrong] ^= 1
    received = np.packbits(bits.astype(np.uint8)).tobytes()
    soft = soft_for(model, received, weak=wrong)
    on = ir.IndependentRalcwi({"ralcwi_soft_fec": True})
    on.feed(received, soft=soft)
    assert on.corrected == 1 and on.corrected_bits == 3
    off = ir.IndependentRalcwi({})
    off.feed(received, soft=soft)
    assert off.corrected == 0
    assert not ir.soft_correction({"ralcwi_soft_fec": True, "ralcwi_fec": False})


def test_soft_option_is_opt_in_and_needs_the_hard_correction():
    from core.ui import audio_options as options
    assert options.check_value({}, "ralcwi_soft_fec") is False
    assert options.check_enabled({"ralcwi_fec": False})["ralcwi_soft_fec"] is False
    assert options.check_enabled({})["ralcwi_soft_fec"] is True
