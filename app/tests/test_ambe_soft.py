# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import numpy as np
import pytest

from core.audio import independent_ambe
from core.audio.ambe_adapter import fec_demod_with_errors
from core.protocol import ambe_soft
from core.protocol.ambe_soft import soft_decode_block

pytestmark = pytest.mark.skipif(not independent_ambe.available(),
                                reason="AMBE+2 decoder not available")


def codeword_block(c0_data, c1_data, rng):
    """A 9-byte block whose C0/C1 are exact codewords (C2/C3 random)."""
    bits = rng.integers(0, 2, 72).astype(np.uint8)
    bits[ambe_soft._C0_BITS] = ambe_soft._C0_WORDS[c0_data]
    bits[ambe_soft._C1_BITS] = ambe_soft._GOLAY23[c1_data] ^ ambe_soft._c1_pn(c0_data)
    return bits


def test_codewords_decode_without_errors():
    rng = np.random.default_rng(1)
    for c0, c1 in ((0, 0), (4095, 1), (1234, 3210)):
        block = np.packbits(codeword_block(c0, c1, rng)).tobytes()
        assert fec_demod_with_errors(block).total_errors == 0
        result = soft_decode_block(block, 1.0 - 2.0*np.unpackbits(np.frombuffer(block, np.uint8)))
        assert result.payload == block and result.total_errors == 0


def test_soft_values_fix_errors_hard_decoding_cannot():
    rng = np.random.default_rng(2)
    bits = codeword_block(1234, 3210, rng)
    truth = fec_demod_with_errors(np.packbits(bits).tobytes()).payload
    soft = 3.0 * (1.0 - 2.0*bits)
    flip = ambe_soft._C1_BITS[[12, 14, 16, 18]]  # four C1 data bits: beyond hard Golay
    soft[flip] = -0.2 * np.sign(soft[flip])      # flipped, but barely
    hard = np.packbits((soft <= 0).astype(np.uint8)).tobytes()
    assert fec_demod_with_errors(hard).payload != truth
    result = soft_decode_block(hard, soft)
    assert fec_demod_with_errors(result.payload).payload == truth
    assert (result.c0_errors, result.total_errors) == (0, 4)


def test_rejects_wrong_sizes():
    with pytest.raises(ValueError):
        soft_decode_block(bytes(8), np.zeros(72))
    with pytest.raises(ValueError):
        soft_decode_block(bytes(9), np.zeros(71))


def test_protocol_service_attaches_soft_blocks_for_the_burst():
    from std_t98_multi_protocol_service import _soft_voice_fec
    rng = np.random.default_rng(3)
    bits = np.concatenate([codeword_block(d, 4095 - d, rng) for d in (1, 2, 3, 4)])
    payload = np.packbits(bits).tobytes()
    soft = 1.0 - 2.0*bits
    result = _soft_voice_fec(payload, {"TCH1": soft[:144], "TCH2": soft[144:]})
    assert bytes.fromhex(result["blocks"]) == payload
    assert result["errors"] == [[0, 0]] * 4


def test_flywheel_stats_count_probes_and_log(tmp_path):
    from ipc.message_schema import FRAME_FLAG_FLYWHEEL, FRAME_FLAG_SOFT_SYMBOLS, FramePacket
    from std_t98_multi_protocol_service import FlywheelStats
    from core.protocol.frame_layout import encode_soft_symbols
    stats = FlywheelStats(tmp_path / "fly.log")
    rng = np.random.default_rng(5)

    def probe(slot, now):
        symbols = encode_soft_symbols(rng.choice([-3.0, -1.0, 1.0, 3.0], 192))
        stats.probe(FramePacket(0, 0, 1, FRAME_FLAG_FLYWHEEL | FRAME_FLAG_SOFT_SYMBOLS, symbols, slot), now)

    for _ in range(5):
        probe(1, 50.0)
    assert stats.probes == 0                  # no confirmed call on channel 1 yet
    stats.received(1, True, 99.0)
    for _ in range(20):
        probe(2, 100.0)
    stats.maybe_log(100.0)
    stats.maybe_log(110.0)  # within the interval: no second line
    lines = (tmp_path / "fly.log").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1 and "probes=20" in lines[0] and "received traffic=1 sacch_ok=1" in lines[0]
    assert " 2:20/" in lines[0]
    assert stats.sacch_ok <= stats.traffic <= stats.rich_ok <= stats.probes == 20


def test_recovered_voice_burst_is_marked():
    from std_t98_multi_protocol_service import _voice_burst
    from ipc.message_schema import FramePacket
    fields = {"TCH1": "0" * 144, "TCH2": "1" * 144}
    packet = FramePacket(7, 0, 4, 0, np.zeros(192, np.int8), 1)
    sacch = {"CRC_OK": True, "CallStat": 0}
    burst = _voice_burst(packet, 4, fields, {}, {"Parity_OK": True, "M": 3}, sacch, "CSM1", 2, 9, recovered=True)
    assert burst.quality["recovered"] is True and burst.quality["missed"] == 2 and len(burst.payload) == 36
    plain = _voice_burst(packet, 4, fields, {}, {"Parity_OK": True, "M": 3}, sacch, "CSM1", 0, 10)
    assert "recovered" not in plain.quality
