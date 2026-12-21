#!/usr/bin/env python3
# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Make tests/fixtures/dqpsk_reference_vectors.json from made-up values only.

The earlier vectors were cut from a real reception (a real CSM, a reference
station's position, receiver serial numbers and live satellite observations).
These are synthetic: the CSM is 123456789, the reference point is at sea
(30 N, 140 E, 0 m), the descriptors say TEST/EXAMPLE, and the observations are
invented numbers in valid ranges. They exercise the same encodings (PICH
convolutional code + CRC6 + BCD, RTCM3 framing + CRC24Q, PN9 whitening, 1005 /
1033 / GPS and Galileo MSM4 layouts) that the decoders are tested against.

    python tests/fixtures/make_dqpsk_reference_vectors.py
"""
import json
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.analysis.dqpsk_fields import crc24q, decode_packet  # noqa: E402
from core.analysis.dqpsk_rtcm import PN9, decode_pich  # noqa: E402

CSM = "123456789"
FIRST_PN9_INDEX = 231     # where the tests start whitening the first packet


class BitWriter:
    def __init__(self):
        self.bits = []

    def put(self, value, width):
        if value < 0:
            value += 1 << width
        if not 0 <= value < 1 << width:
            raise ValueError(f"{value} does not fit in {width} bits")
        self.bits += [(value >> (width - 1 - i)) & 1 for i in range(width)]

    def text(self, value):
        data = value.encode("ascii")
        self.put(len(data), 8)
        for byte in data:
            self.put(byte, 8)

    def body(self):
        bits = self.bits + [0] * (-len(self.bits) % 8)
        return bytes(int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8))


def frame(body):
    header = bytes([0xD3, len(body) >> 8, len(body) & 0xFF]) + body
    return header + crc24q(header).to_bytes(3, "big")


def geodetic_to_ecef(lat_deg, lon_deg, height_m):
    a, e2 = 6378137.0, 6.6943799901413165e-3
    lat, lon = math.radians(lat_deg), math.radians(lon_deg)
    n = a / math.sqrt(1 - e2 * math.sin(lat) ** 2)
    return ((n + height_m) * math.cos(lat) * math.cos(lon), (n + height_m) * math.cos(lat) * math.sin(lon),
            (n * (1 - e2) + height_m) * math.sin(lat))


def msg_1005():
    w = BitWriter()
    w.put(1005, 12); w.put(0, 12); w.put(0, 6)                        # type, station, ITRF
    w.put(1, 1); w.put(0, 1); w.put(1, 1); w.put(0, 1)                # GPS, GLONASS, Galileo, ref station
    x, y, z = (round(v / 0.0001) for v in geodetic_to_ecef(30.0, 140.0, 0.0))
    w.put(x, 38); w.put(1, 1); w.put(0, 1)                            # X, single oscillator, reserved
    w.put(y, 38); w.put(0, 2); w.put(z, 38)                           # Y, quarter cycle, Z
    return frame(w.body())


def msg_1033():
    w = BitWriter()
    w.put(1033, 12); w.put(0, 12)
    w.text("TESTANTENNA"); w.put(1, 8); w.text("TEST0001")
    w.text("EXAMPLE RECEIVER"); w.text("1.0.0"); w.text("0000000000000001")
    return frame(w.body())


def msg_msm4(msg_type, satellites, signals, tow_ms, seed):
    rng = np.random.default_rng(seed)
    w = BitWriter()
    w.put(msg_type, 12); w.put(0, 12)
    w.put(tow_ms, 30); w.put(1, 1); w.put(0, 3)                        # epoch, multiple message, IODS
    w.put(0, 7); w.put(1, 2); w.put(0, 2); w.put(0, 1); w.put(0, 3)   # reserved, clock, ext clock, smoothing
    for sat in range(1, 65):
        w.put(int(sat in satellites), 1)
    for sig in range(1, 33):
        w.put(int(sig in signals), 1)
    cells = [(s, g) for s in satellites for g in signals]
    for _ in cells:
        w.put(1, 1)
    for _ in satellites:
        w.put(int(rng.integers(66, 86)), 8)                           # rough range, whole ms
    for _ in satellites:
        w.put(int(rng.integers(0, 1024)), 10)                         # rough range, 1/1024 ms
    for _ in cells:
        w.put(int(rng.integers(-8000, 8000)), 15)                     # fine pseudorange
    for _ in cells:
        w.put(int(rng.integers(-1000000, 1000000)), 22)               # fine phase range
    for _ in cells:
        w.put(int(rng.integers(0, 16)), 4)                            # lock time
    for _ in cells:
        w.put(0, 1)                                                   # half cycle
    for _ in cells:
        w.put(int(rng.integers(30, 50)), 6)                           # CNR
    return frame(w.body())


def pich_vector(csm):
    digits = [int(c) for c in csm]
    info = [b for d in digits for b in ((d >> 3) & 1, (d >> 2) & 1, (d >> 1) & 1, d & 1)] + [0] * 12
    crc = 0x3F
    for bit in info:
        feedback = ((crc >> 5) & 1) ^ bit
        crc = ((crc << 1) & 63) ^ (3 if feedback else 0)
    decoded = info + [(crc >> (5 - i)) & 1 for i in range(6)] + [0] * 6
    state, pairs = 0, []
    for bit in decoded:
        reg = (state << 1) | bit
        pairs.append(((reg & 0x2B).bit_count() & 1, (reg & 0x3D).bit_count() & 1))
        state = reg & 31
    # decode_pich reads rx.reshape(8, 15).T.reshape(60, 2): undo that interleave.
    rx = np.array(pairs, dtype=np.uint8).reshape(15, 8).T.reshape(-1)
    result = decode_pich(rx)
    assert result == dict(validated=True, csm=csm, viterbi_errors=0, crc6_ok=True), result
    return {
        "encoded_120_bits_hex": np.packbits(rx).tobytes().hex(),
        "decoded_60_bits": "".join(map(str, decoded)),
        "information_48_bits_hex": f"{int(''.join(map(str, info)), 2):012x}",
        "expected_crc6_hex": f"{crc:02x}",
        "expected_csm": csm,
        "expected_viterbi_errors": 0,
    }


def main():
    packets = [msg_1005(), msg_1033(),
               msg_msm4(1074, [1, 5, 10], [2, 15], 100_000_000, seed=1),
               msg_msm4(1094, [2, 11], [2, 23], 100_000_000, seed=2)]
    vectors, index = [], FIRST_PN9_INDEX
    for packet in packets:
        clear = np.unpackbits(np.frombuffer(packet, dtype=np.uint8))
        whitened = clear ^ PN9[(index + np.arange(len(clear))) % 511]
        vectors.append({
            "type": int.from_bytes(packet[3:5], "big") >> 4,
            "rtcm_packet_hex": packet.hex(),
            "raw_whitened_packet_hex": np.packbits(whitened).tobytes().hex(),
            "raw_valid_bits": len(clear),
            "pn9_index_at_this_packet_first_bit": index,
            "crc24q_hex": packet[-3:].hex(),
            "expected_fields": decode_packet(packet),
        })
        index = (index + len(clear)) % 511
    geodetic = vectors[0]["expected_fields"]["geodetic"]
    assert abs(geodetic["latitude_deg"] - 30.0) < 1e-6 and abs(geodetic["longitude_deg"] - 140.0) < 1e-6
    assert vectors[1]["expected_fields"]["receiver_serial"] == "0000000000000001"
    assert vectors[2]["expected_fields"]["satellite_ids"] == ["G01", "G05", "G10"]
    data = {
        "schema_version": 2,
        "note": "Synthetic vectors (made-up CSM, position, descriptors and observations); "
                "regenerate with make_dqpsk_reference_vectors.py.",
        "bit_order": "MSB first",
        "crc24q_check": {"ascii": "123456789", "expected_crc_hex": f"{crc24q(b'123456789'):06X}"},
        "pn9": {"initial_bits": "111111111", "recurrence": "s[n]=s[n-9] XOR s[n-5]",
                "prefix_64_bits": "".join(map(str, PN9[:64])), "period_bits": 511},
        "pich": pich_vector(CSM),
        "rtcm_packet_vectors": vectors,
    }
    out = Path(__file__).with_name("dqpsk_reference_vectors.json")
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
