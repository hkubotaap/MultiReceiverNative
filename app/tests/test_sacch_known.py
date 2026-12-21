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

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.protocol.sacch import decode_sacch
from core.protocol.sacch_known import MAX_DISTANCE, KnownSacch, decode_sacch_known
from test_soft_decoding import encode_sacch


def flip(bits, positions):
    out = list(bits)
    for position in positions:
        out[position] = "1" if out[position] == "0" else "0"
    return "".join(out)


def message(rng):
    return [rng.randrange(2) for _ in range(26)]


def test_a_burst_too_noisy_for_the_crc_is_read_as_the_calls_known_word():
    rng = random.Random(11)
    known, bits = KnownSacch(), encode_sacch(message(rng))
    for _ in range(2):                                   # confirmed by two CRC-good frames
        assert decode_sacch_known(bits, None, known)["CRC_OK"]
    reference = decode_sacch(bits)
    recovered = 0
    for _ in range(200):
        noisy = flip(bits, rng.sample(range(60), 9))
        plain = decode_sacch(noisy)
        result = decode_sacch_known(noisy, None, known)
        if not plain["CRC_OK"]:
            assert result["CRC_OK"] and result["KnownMatch"]
            assert {k: result[k] for k in ("F", "Wr", "MsgType", "CallStat", "UserCode", "MakerCode")} == {
                k: reference[k] for k in ("F", "Wr", "MsgType", "CallStat", "UserCode", "MakerCode")}
            assert result["BitErrors"] <= MAX_DISTANCE
            recovered += 1
    assert recovered > 20


def test_a_word_seen_once_is_not_trusted():
    rng = random.Random(12)
    known, bits = KnownSacch(), encode_sacch(message(rng))
    assert decode_sacch_known(bits, None, known)["CRC_OK"]
    noisy = flip(bits, range(0, 60, 6))
    if not decode_sacch(noisy)["CRC_OK"]:
        assert not decode_sacch_known(noisy, None, known)["CRC_OK"]
    assert known.matched == 0


def test_known_matches_are_not_learnt_and_clear_forgets_the_call():
    rng = random.Random(13)
    known, bits = KnownSacch(), encode_sacch(message(rng))
    for _ in range(2):
        decode_sacch_known(bits, None, known)
    for _ in range(100):
        noisy = flip(bits, rng.sample(range(60), 9))
        decode_sacch_known(noisy, None, known)
    assert len(known.words) == 1 or all(seen < 2 for _w, seen in list(known.words.values())[1:])
    known.clear()
    noisy = flip(bits, range(0, 60, 4))
    assert known.match(noisy) is None


def test_random_bits_do_not_pass_as_a_known_word():
    rng = random.Random(14)
    known = KnownSacch()
    for _ in range(3):
        bits = encode_sacch(message(rng))
        for _ in range(2):
            decode_sacch_known(bits, None, known)
    false = sum(decode_sacch_known("".join(rng.choice("01") for _ in range(60)), None, known).get("KnownMatch", False)
                for _ in range(20000))
    assert false == 0


def test_without_a_known_object_it_is_plain_decode_sacch():
    rng = random.Random(15)
    bits = flip(encode_sacch(message(rng)), [3, 20, 41])
    assert decode_sacch_known(bits) == decode_sacch(bits)


def test_a_crc_in_reversed_bit_order_is_not_accepted():
    from core.protocol.pich import crc12_check
    from core.protocol.sacch import _sacch_result

    rng = random.Random(16)
    msg = message(rng)
    register = [1] * 6
    for bit in msg:
        feedback = bit ^ register[5]
        register = [feedback, register[0] ^ feedback, register[1] ^ feedback, register[2], register[3], register[4] ^ feedback]
    assert _sacch_result(msg + register[::-1], 0)["CRC_OK"]          # the real order
    assert not _sacch_result(msg + register, 0)["CRC_OK"] or register == register[::-1]
    ok, calculated = crc12_check([0] * 80, [0] * 12)
    assert not crc12_check([0] * 80, calculated[::-1])[0] or calculated == calculated[::-1]
