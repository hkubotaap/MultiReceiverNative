# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's audio_packets.exe (audio/voice_packets.cpp) against ipc/message_schema.py: decode, the errors and the re-encode of the audio service's packets."""
import json
from pathlib import Path
import random
import struct
import subprocess
import sys

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "audio_packets.exe", NATIVE / "build" / "audio_packets.exe",
                        NATIVE / "build" / "Release" / "audio_packets.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="audio_packets.exe is not built")
sys.path.insert(0, str(APP))

from ipc.message_schema import (SecretCrackRequestPacket, SecretCrackResultPacket, VoiceBurstPacket, SECRET_BURST_BYTES_AMBE_2450,
                                VOICE_FORMAT_AMBE_2450, VOICE_FORMAT_RAW_3600)


def native(cases):
    result = subprocess.run([str(EXE)], input=json.dumps(dict(cases=cases)).encode("utf-8"), capture_output=True, timeout=60)
    return json.loads(result.stdout.decode("utf-8"))["results"]


def python_voice(data):
    try:
        p = VoiceBurstPacket.decode(data)
    except Exception as exc:
        return dict(error=str(exc))
    return dict(sequence=p.sequence, channel_id=p.channel_id, call_stat=p.call_stat, key_id=p.key_id, burst_index=p.burst_index, payload_format=p.payload_format,
                payload=p.payload.hex(), quality=p.quality, reencoded=p.encode().hex())


def python_result(data):
    try:
        p = SecretCrackResultPacket.decode(data)
    except Exception as exc:
        return dict(error=str(exc))
    try:
        again = p.encode().hex()
    except Exception:
        again = None
    return dict(sequence=p.sequence, channel_id=p.channel_id, session_id=p.session_id, resolved_key=p.resolved_key, result_source=p.result_source, reencoded=again)


def python_request(data):
    try:
        p = SecretCrackRequestPacket.decode(data)
    except Exception as exc:
        return dict(error=str(exc))
    try:
        again = p.encode().hex()
    except Exception:
        again = None
    return dict(sequence=p.sequence, channel_id=p.channel_id, session_id=p.session_id, current_key=p.current_key, burst_count=p.burst_count, payload=p.payload.hex(), reencoded=again)


def random_voice(rng):
    fmt = rng.choice([VOICE_FORMAT_AMBE_2450, VOICE_FORMAT_AMBE_2450, VOICE_FORMAT_RAW_3600])
    size = 7 if fmt == VOICE_FORMAT_AMBE_2450 else 9
    quality = rng.choice([None, None, {}, {"codec": "ralcwi", "crc": 3, "x": [1, 2.5, None], "name": "テスト"}, {"rf_ns": 123456789012, "recovered": True}])
    packet = VoiceBurstPacket(rng.randrange(2**32), rng.randrange(2**16), rng.randrange(256), rng.randrange(2**16), rng.randrange(2**32), fmt,
                              bytes(rng.randrange(256) for _ in range(size * rng.randrange(0, 6))), quality)
    return packet.encode()


def damage(rng, data):
    kind = rng.randrange(8)
    if kind == 0 and data:
        return data[:rng.randrange(len(data))]
    if kind == 1:
        return data + bytes([rng.randrange(256)])
    if kind == 2 and len(data) > 4:
        position = rng.randrange(min(len(data), 19))
        return data[:position] + bytes([rng.randrange(256)]) + data[position + 1:]
    return data


@pytest.mark.parametrize("seed", range(30))
def test_voice_bursts(seed):
    rng = random.Random(seed)
    cases = [damage(rng, random_voice(rng)) for _ in range(60)]
    got = native([dict(kind="voice", hex=c.hex()) for c in cases])
    for data, reply in zip(cases, got):
        want = python_voice(data)
        if "error" in want and "error" in reply and ("Expecting" in want["error"] or "Extra data" in want["error"] or "Invalid control" in want["error"] or "Unterminated" in want["error"]):
            continue   # the text of a JSON parser error is the parser's
        assert reply == want, data.hex()


@pytest.mark.parametrize("seed", range(10))
def test_secret_packets(seed):
    rng = random.Random(seed)
    header = struct.Struct("<HHIHHHBB")
    results, requests = [], []
    for _ in range(80):
        results.append(header.pack(rng.choice([1, 1, 1, 2]), rng.choice([5, 5, 5, 4]), rng.randrange(2**32), rng.randrange(2**16), rng.randrange(2**16), rng.choice([0, 1, 5, 32767, 32768, 65535]),
                                   rng.randrange(4), rng.choice([0, 1, 5, 15, 16, 255])))
        count = rng.randrange(0, 4)
        requests.append(header.pack(1, rng.choice([4, 4, 4, 5]), rng.randrange(2**32), rng.randrange(2**16), rng.randrange(2**16), rng.choice([0, 7, 32767, 40000]), count if rng.random() < .9 else count + 1,
                                    rng.choice([0, 3, 15, 16])) + bytes(rng.randrange(256) for _ in range(count * SECRET_BURST_BYTES_AMBE_2450)))
    results += [b"", b"\x01", results[0][:-1], results[0] + b"x"]
    requests += [b"", requests[0][:5]]
    for data, reply in zip(results, native([dict(kind="result", hex=d.hex()) for d in results])):
        assert reply == python_result(data), data.hex()
    for data, reply in zip(requests, native([dict(kind="request", hex=d.hex()) for d in requests])):
        assert reply == python_request(data), data.hex()
