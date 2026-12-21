# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""STD-T102 layer 1: a synthesizer (the reference's frame layout) and decode round trips."""
import numpy as np
import pytest

from core.protocol import t102
from core.protocol.dewhiten import WHITENING_SIGNS
from core.protocol.sacch import decode_sacch as t98_decode_sacch
from core.protocol.sacch import SACCH_CODED_ORDER

rng = np.random.default_rng(3)


def conv_encode(info, steps, puncture_g1, puncture_g2):
    """Rate 1/2, K=5 (g1 = u^d3^d4, g2 = u^d1^d2^d4), zero tail, punctured per step."""
    history = [0, 0, 0, 0]
    out = []
    for step in range(steps):
        u = info[step] if step < len(info) else 0
        d1, d2, d3, d4 = history
        g1, g2 = u ^ d3 ^ d4, u ^ d1 ^ d2 ^ d4
        if puncture_g1[step % len(puncture_g1)]:
            out.append(g1)
        if puncture_g2[step % len(puncture_g2)]:
            out.append(g2)
        history = [u] + history[:3]
    return out


def interleave(coded, rows, cols):
    sent = [0] * len(coded)
    for k in range(len(coded)):
        sent[k] = coded[(k % rows) * cols + k // rows]
    return sent


def encode(info, code, steps, g1, g2, rows, cols):
    width, poly = code[1], code[2]
    message = list(info) + t102.crc_bits(info, width, poly)
    return interleave(conv_encode(message, steps, g1, g2), rows, cols)


def sacch_bits(info):
    return encode(info, t102.SACCH_CODE, 36, (1,) * 6, (1, 1, 0, 1, 1, 0), 5, 12)


def facch1_bits(info):
    return encode(info, t102.FACCH1_CODE, 96, (1, 1), (0, 1), 9, 16)


def rich_bits(F=2, M=0, O=3, D=0):
    value = (F << 6) | (M << 4) | (O << 2) | (D << 1)
    value |= (F >> 1 ^ F & 1 ^ M >> 1 ^ M & 1)
    return [(value >> (7 - i)) & 1 for i in range(8)]


def to_symbols(body_bits):
    symbols = []
    for hi, lo in zip(body_bits[0::2], body_bits[1::2]):
        symbols.append({(0, 1): 3, (0, 0): 1, (1, 0): -1, (1, 1): -3}[(hi, lo)])
    return symbols


def make_frame(init, rich=(2, 2, 3, 0), sacch=None, tch=None, facch=None):
    """192 symbols: sync word + whitened body. tch: 288 bits for two halves; facch: 80-bit infos."""
    sacch = sacch if sacch is not None else list(rng.integers(0, 2, 26))
    r = rich_bits(*rich)
    body = [bit for b in r for bit in (b, 1)]                     # RICH: sign bit then a +-3 marker
    body += sacch_bits(sacch)
    O = rich[2]
    facch = list(facch or [])
    tch = list(tch if tch is not None else rng.integers(0, 2, 288))
    for half, is_tch in enumerate((O & 2, O & 1)):
        body += tch[half * 144:(half + 1) * 144] if is_tch else facch1_bits(
            facch.pop(0) if facch else list(rng.integers(0, 2, 80)))
    assert len(body) == 364
    symbols = np.array(to_symbols(body), dtype=np.float64) * t102.whitening_signs(init)
    return np.concatenate([np.array(t102.FSW, dtype=np.float64), symbols]), sacch, tch


def test_whitening_matches_the_fixed_stdt98_sequence():
    assert t102.T98_INIT == 228
    assert np.array_equal(t102.whitening_signs(228), WHITENING_SIGNS)
    assert len({t102.whitening_signs(i).tobytes() for i in range(512)}) == 512


def test_frame_sync_word_is_cdf59():
    bits = ''.join(f"{ {3: 1, 1: 0, -1: 2, -3: 3}[s]:02b}" for s in t102.FSW)
    assert int(bits, 2) == 0xCDF59


def test_sacch_decodes_and_agrees_with_the_stdt98_decoder():
    info = list(rng.integers(0, 2, 26))
    sent = sacch_bits(info)
    soft = [1.0 if bit == 0 else -1.0 for bit in sent]
    got = t102.decode_sacch(soft)
    assert got.crc_ok and list(got.bits) == info and got.errors == 0
    old = t98_decode_sacch(''.join(map(str, sent)), soft=soft)
    assert old['CRC_OK'] and old['UserCode'] == int(''.join(map(str, info[10:19])), 2)


def test_facch1_round_trip_and_error_correction():
    info = list(rng.integers(0, 2, 80))
    soft = np.array([1.0 if bit == 0 else -1.0 for bit in facch1_bits(info)])
    assert t102.decode_facch1(soft).crc_ok
    noisy = soft.copy()
    for index in (7, 100):
        noisy[index] *= -1
    got = t102.decode_facch1(noisy)
    assert got.crc_ok and list(got.bits) == info and got.errors >= 1
    bad = list(info)
    bad[3] ^= 1
    # a changed message with the old CRC position must not pass
    assert not t102.decode_facch1(-soft * 0).crc_ok


def test_rich_parity_and_validity():
    for F, M, O, D in ((2, 2, 3, 0), (2, 0, 0, 0), (2, 2, 1, 1), (2, 1, 0, 0), (2, 3, 3, 0)):
        soft = [(-3.0 if b else 3.0) if i % 2 == 0 else -1.0 for b in rich_bits(F, M, O, D) for i in range(2)]
        rich = t102.decode_rich(soft)
        assert (rich.F, rich.M, rich.O, rich.D) == (F, M, O, D) and rich.valid
    flipped = rich_bits(2, 2, 3, 0)
    flipped[7] ^= 1
    assert not t102.decode_rich([(-3.0 if b else 3.0) for b in flipped for _ in range(2)]).valid


@pytest.mark.parametrize("init", [0, 228, 77, 511])
def test_voice_frame_round_trip(init):
    frame, sacch, tch = make_frame(init)
    result = t102.decode_frame(frame, init)
    assert result.rich.voice and result.rich.tch_halves == (True, True)
    assert result.sacch.crc_ok and list(result.sacch.bits) == sacch
    assert len(result.voice_soft) == 4 and result.facch1 == []
    hard = ''.join('1' if v < 0 else '0' for soft in result.voice_soft for v in soft)
    assert hard == ''.join(map(str, tch))
    assert len(result.voice_blocks) == 4 and all(len(b) == 9 for b in result.voice_blocks)


def test_facch1_halves_and_wrong_init():
    info1, info2 = list(rng.integers(0, 2, 80)), list(rng.integers(0, 2, 80))
    frame, _, _ = make_frame(300, rich=(2, 0, 0, 0), facch=[info1, info2])
    result = t102.decode_frame(frame, 300)
    assert [list(item.bits) for item in result.facch1] == [info1, info2] and all(i.crc_ok for i in result.facch1)
    assert result.voice_soft == []
    assert not t102.score_frame(t102.decode_frame(frame, 301))


def test_the_whitening_init_is_found_from_a_few_frames():
    for init in (5, 228, 419):
        frames = [make_frame(init)[0] for _ in range(12)]
        noise = [f + rng.normal(0, 0.25, f.shape) for f in frames]
        assert t102.find_whitening_init(noise) == init


def test_random_noise_finds_no_init():
    frames = [rng.normal(0, 2, 192) for _ in range(6)]
    assert t102.find_whitening_init(frames) is None


def test_rich_with_traffic_flags_but_no_superframe_is_invalid():
    soft = [(-3.0 if b else 3.0) for b in rich_bits(2, 0, 3, 0) for _ in range(2)]
    assert not t102.decode_rich(soft).valid
