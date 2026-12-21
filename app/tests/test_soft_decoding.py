# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import random
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.protocol.dewhiten import dewhiten, dewhiten_soft
from core.protocol.frame_layout import (decode_soft_symbols, encode_soft_symbols, parse_frame_symbols,
                                        quantize_float_symbols, soft_bit_values, split_soft_bits,
                                        symbols_to_binary_string)
from core.protocol.pich import decode_nonvoice_tch, decode_pich
from core.protocol.sacch import SACCH_CODED_ORDER, TRELLIS, decode_sacch
from ipc.message_schema import FRAME_FLAG_SOFT_SYMBOLS, FRAME_FLAG_SYNC_DETECTED, FramePacket
from test_tch_nonvoice import encode_coded_tch


def sacch_crc(msg):
    register = [1, 1, 1, 1, 1, 1]
    for bit in msg:
        feedback = bit ^ register[5]
        register = [feedback, register[0] ^ feedback, register[1] ^ feedback, register[2], register[3], register[4] ^ feedback]
    return [register[5], register[4], register[3], register[2], register[1], register[0]]


def encode_sacch(msg):
    """Reference encoder (inverse of decode_sacch) for 26 message bits."""
    state, coded = 0, []
    for bit in msg + sacch_crc(msg) + [0, 0, 0, 0]:
        state, g1, g2 = TRELLIS[(state, bit)]
        coded += [g1, g2]
    out = [0] * 60
    for position, index in enumerate(SACCH_CODED_ORDER):
        if index is not None:
            out[index] = coded[position]
    return "".join(map(str, out))


def as_soft(bits, amplitude=1.0):
    return np.array([amplitude if bit == "0" else -amplitude for bit in bits])


def test_soft_symbol_encoding_never_changes_the_hard_decision():
    rng = np.random.default_rng(3)
    edges = np.array([2.0, -2.0, 0.0, 1e-6, -1e-6, 2.0 + 1e-6, -2.0 + 1e-6, 2.03, -1.97, 0.03, -0.03])
    raw = np.concatenate((rng.normal(0, 2.5, 20000), edges, edges + 1 / 32, edges - 1 / 32)).astype(np.float32)
    encoded = encode_soft_symbols(raw)
    assert encoded.dtype == np.int8
    np.testing.assert_array_equal(quantize_float_symbols(decode_soft_symbols(encoded)), quantize_float_symbols(raw))
    assert np.max(np.abs(decode_soft_symbols(encoded) - np.clip(raw, -127 / 16, 127 / 16))) <= 1 / 16 + 1e-6


def test_soft_bits_and_dewhitening_match_the_hard_path():
    rng = np.random.default_rng(4)
    raw = rng.choice([-3.0, -1.0, 1.0, 3.0], 192) + rng.normal(0, 0.4, 192)
    hard_bits = symbols_to_binary_string(dewhiten(quantize_float_symbols(raw)))
    soft = soft_bit_values(dewhiten_soft(raw))
    assert "".join("0" if value > 0 else "1" for value in soft) == hard_bits
    hard_fields = parse_frame_symbols(dewhiten(quantize_float_symbols(raw)))
    soft_fields = split_soft_bits(soft)
    assert {name: len(value) for name, value in soft_fields.items()} == {name: len(value) for name, value in hard_fields.items()}


def test_soft_and_hard_decoders_agree_on_clean_input():
    rng = random.Random(5)
    for _ in range(30):
        msg = [rng.randrange(2) for _ in range(26)]
        bits = encode_sacch(msg)
        hard, soft = decode_sacch(bits), decode_sacch(bits, as_soft(bits, 2.5))
        assert hard["CRC_OK"] and hard == soft and soft["BitErrors"] == 0
        message = bytes(rng.randrange(256) for _ in range(10))
        coded = encode_coded_tch(message)
        assert decode_nonvoice_tch(coded, as_soft(coded)) == {"data": message, "CRC_OK": True, "BitErrors": 0}
        assert decode_pich(coded, as_soft(coded)) == decode_pich(coded)


def test_soft_decoding_recovers_more_noisy_frames_than_hard():
    rng = np.random.default_rng(6)
    hard_ok = soft_ok = 0
    for _ in range(300):
        msg = [int(bit) for bit in rng.integers(0, 2, 26)]
        received = as_soft(encode_sacch(msg)) + rng.normal(0, 0.75, 60)
        hard_bits = "".join("0" if value > 0 else "1" for value in received)
        hard_ok += decode_sacch(hard_bits)["CRC_OK"]
        result = decode_sacch(hard_bits, received)
        soft_ok += result["CRC_OK"] and result["UserCode"] == int("".join(map(str, msg[10:19])), 2)
    assert soft_ok > hard_ok + 30, (hard_ok, soft_ok)


def test_soft_decoding_does_not_raise_false_crc_passes_on_noise():
    rng = np.random.default_rng(7)
    passes = 0
    for _ in range(2000):
        received = rng.normal(0, 1.0, 60)
        passes += decode_sacch("0" * 60, received)["CRC_OK"]
    assert passes < 2000 * 0.05          # two accepted CRC bit orders: ~1/32 by chance


def test_soft_frame_packet_round_trip():
    raw = np.random.default_rng(8).normal(0, 2.5, 192)
    packet = FramePacket(sequence=1, monotonic_ns=2, channel_id=3,
                         flags=FRAME_FLAG_SYNC_DETECTED | FRAME_FLAG_SOFT_SYMBOLS, symbols=encode_soft_symbols(raw))
    decoded = FramePacket.decode(packet.encode())
    assert decoded.flags & FRAME_FLAG_SOFT_SYMBOLS
    np.testing.assert_array_equal(quantize_float_symbols(decode_soft_symbols(decoded.symbols)), quantize_float_symbols(raw))
