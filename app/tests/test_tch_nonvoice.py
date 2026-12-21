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

from core.protocol.pich import crc12_check, decode_nonvoice_tch, decode_pich
from core.protocol.sacch import TRELLIS

# One 非音声2 (RICH M=4) frame received on 3T CH76: TCH1 + TCH2, 36 bytes as stored in .t98raw.
RECEIVED = bytes.fromhex("abd49daac27136cb23d0e3c4f8cc6c07bd56519cc51a269540544fb85cde1319b71f25e0")


def encode_coded_tch(message: bytes) -> str:
    """Reference encoder (inverse of decode_coded_tch): CRC12, K=5 code, 3/4 puncture, 9x16 interleave."""
    msg = [int(b) for byte in message for b in f"{byte:08b}"]
    assert len(msg) == 80
    _ok, crc = crc12_check(msg, [0] * 12)
    state, coded = 0, []
    for bit in msg + crc + [0, 0, 0, 0]:                        # 4 tail bits flush the encoder
        state, g1, g2 = TRELLIS[(state, bit)]
        coded.append((g1, g2))
    punctured = []
    for first, second in zip(coded[0::2], coded[1::2]):          # keep g1 | g1 g2 per two steps
        punctured += [first[0], second[0], second[1]]
    out = [0] * 144
    for col in range(16):
        for row in range(9):
            out[col * 9 + row] = punctured[row * 16 + col]
    return "".join(map(str, out))


def test_received_m4_frame_decodes_with_valid_crc():
    bits = "".join(f"{b:08b}" for b in RECEIVED)
    tch1, tch2 = decode_nonvoice_tch(bits[:144]), decode_nonvoice_tch(bits[144:])
    assert tch1["CRC_OK"] and tch1["data"] == bytes.fromhex("d86654011f000c9fb613")
    assert tch2["CRC_OK"] and tch2["data"] == bytes.fromhex("24313a18618b2e0000c1")
    assert tch1["BitErrors"] <= 1 and tch2["BitErrors"] <= 1


def flip(bits, *positions):
    out = list(bits)
    for position in positions:
        out[position] = "1" if out[position] == "0" else "0"
    return "".join(out)


def test_round_trip_any_payload_and_every_single_bit_error_is_corrected():
    rng = random.Random(7)
    for _ in range(20):
        message = bytes(rng.randrange(256) for _ in range(10))
        coded = encode_coded_tch(message)
        assert decode_nonvoice_tch(coded) == {"data": message, "CRC_OK": True, "BitErrors": 0}
    message = bytes.fromhex("24313a18618b2e0000c1")
    coded = encode_coded_tch(message)
    for position in range(144):                                  # the punctured code corrects any 1 error
        assert decode_nonvoice_tch(flip(coded, position)) == {"data": message, "CRC_OK": True, "BitErrors": 1}


def test_uncorrectable_errors_are_never_reported_as_valid():
    rng = random.Random(11)
    message = bytes.fromhex("d86654011f000c9fb613")
    coded = encode_coded_tch(message)
    for _ in range(200):
        result = decode_nonvoice_tch(flip(coded, *rng.sample(range(144), 3)))
        assert result["data"] == message or not result["CRC_OK"]   # wrong data must fail CRC12


def test_crc_rejects_a_corrupted_payload_and_pich_shares_the_decoder():
    message = b"STD-T98 OK"
    coded = encode_coded_tch(message)
    pich = decode_pich(coded)
    assert pich["CRC_OK"] and pich["BitErrors"] == 0
    assert pich["CSM"] == message.hex()[:9].upper()              # first 36 bits read as 9 BCD digits
    assert not decode_nonvoice_tch(flip(coded, *range(0, 144, 9)))["CRC_OK"]   # 16 errors: rejected
