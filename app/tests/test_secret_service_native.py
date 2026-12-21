# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's secret_service_native.exe against std_t98_multi_secret_service (core.secret.onnx_cracker.SecretCracker): the same requests give the same keys, sources and cache."""
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import time

import numpy as np
import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "secret_service_native.exe", NATIVE / "build" / "secret_service_native.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="secret_service_native.exe is not built")
sys.path.insert(0, str(APP))
sys.path.insert(0, str(Path(__file__).parent))

from core.crypto.pn_sequence import generate_pn_sequence_196  # noqa: E402
from core.crypto.secret_key import pack_secret_key  # noqa: E402
from core.crypto.secret_voice import THUMBDV_MAP  # noqa: E402
from core.secret.onnx_cracker import SecretCracker  # noqa: E402
from ipc.message_schema import SecretCrackRequestPacket, SecretCrackResultPacket, StatusPacket  # noqa: E402
from test_audio_service_native import plain_voice_payloads  # noqa: E402

MODELS = APP / "models" / "secret_voice"


def clear_bursts(count):
    """Real speech: the four 49-bit frames of each burst (bits) after the FEC."""
    from core.audio.ambe_adapter import fec_demod_with_errors
    bursts = []
    for payload in plain_voice_payloads(count):
        reports = [fec_demod_with_errors(payload[9 * i:9 * i + 9]) for i in range(4)]
        if any(r.bad for r in reports):
            continue
        bits = np.zeros((4, 49), dtype=np.uint8)
        for frame, report in enumerate(reports):
            bits[frame] = np.unpackbits(np.frombuffer(report.payload, dtype=np.uint8))[:49]
        bursts.append(bits)
    return bursts


def scramble(bursts, key):
    """The raw bits a radio would send: clear ^ PN (ThumbDV order), packed as four 7-byte frames per burst."""
    out = b""
    mask = np.zeros((4, 49), dtype=np.uint8) if not key else np.asarray(generate_pn_sequence_196(key), dtype=np.uint8).reshape(4, 49)[:, THUMBDV_MAP]
    for burst in bursts:
        raw = burst ^ mask
        for frame in raw:
            out += np.packbits(np.concatenate([frame, np.zeros(7, dtype=np.uint8)])).tobytes()
    return out


def request(sequence, channel, session, current, payload):
    return SecretCrackRequestPacket(sequence, channel, session, current, len(payload) // 28, payload)


@pytest.fixture(scope="module")
def speech():
    bursts = clear_bursts(200)
    if len(bursts) < 40:
        pytest.skip("not enough plain speech bursts in data/raw")
    return bursts


def run_service(tmp_path, requests, wait=60):
    request_server, result_server, status_server = (socket.socket() for _ in range(3))
    ports = []
    for s in (request_server, result_server, status_server):
        s.bind(("127.0.0.1", 0))
        ports.append(s.getsockname()[1])
        s.close()
    stop = tmp_path / "stop"
    env = dict(os.environ, STD_T98_MULTI_SECRET_REQUEST_SOCKET=f"127.0.0.1:{ports[0]}", STD_T98_MULTI_SECRET_RESULT_SOCKET=f"127.0.0.1:{ports[1]}", STD_T98_SECRET_STOP_FILE=str(stop))
    status_listener = socket.socket()
    status_listener.bind(("127.0.0.1", ports[2]))
    status_listener.listen(1)
    status_listener.settimeout(20)
    process = subprocess.Popen([str(EXE), "--headless", "--app-root", str(APP), "--status-socket", f"127.0.0.1:{ports[2]}"], env=env)
    try:
        status, _ = status_listener.accept()
        status.settimeout(0.2)
        deadline = time.time() + 20
        result = None
        while result is None and time.time() < deadline:
            try:
                result = socket.create_connection(("127.0.0.1", ports[1]), timeout=1)
            except OSError:
                time.sleep(0.1)
        sender = socket.create_connection(("127.0.0.1", ports[0]), timeout=5)
        result.settimeout(wait)
        results, buffer = [], b""
        for packet in requests:
            data = packet.encode()
            sender.sendall(struct.pack(">I", len(data)) + data)
            while len(buffer) < 4 or len(buffer) < 4 + struct.unpack(">I", buffer[:4])[0]:
                chunk = result.recv(4096)
                assert chunk, "the secret service closed the result connection"
                buffer += chunk
            size = struct.unpack(">I", buffer[:4])[0]
            results.append(SecretCrackResultPacket.decode(buffer[4:4 + size]))
            buffer = buffer[4 + size:]
        events = []
        sbuf = b""
        end = time.time() + 1.5
        while time.time() < end:
            try:
                chunk = status.recv(65536)
            except socket.timeout:
                continue
            if not chunk:
                break
            sbuf += chunk
            while len(sbuf) >= 4 and len(sbuf) >= 4 + struct.unpack(">I", sbuf[:4])[0]:
                size = struct.unpack(">I", sbuf[:4])[0]
                events.append(StatusPacket.decode(sbuf[4:4 + size]).to_dict())
                sbuf = sbuf[4 + size:]
        return results, events
    finally:
        stop.write_text("x")
        try:
            process.wait(10)
        except subprocess.TimeoutExpired:
            process.kill()


def test_requests_resolve_like_the_python_cracker(tmp_path, speech):
    keys = [12345, pack_secret_key(3, 777), pack_secret_key(10, 12345)]
    requests = []
    for number, key in enumerate(keys):
        requests.append(request(number * 4, 1, 1, 0, scramble(speech[:10], key)))             # a full search
        requests.append(request(number * 4 + 1, 1, 1, key, scramble(speech[:10], key)))       # the current key again
        requests.append(request(number * 4 + 2, 2, 1, 999, scramble(speech[10:20], key)))     # another call: the cache
    requests.append(request(100, 1, 1, 0, scramble(speech[:10], 0)))                           # plain speech: no key
    requests.append(request(101, 1, 1, 0, scramble(speech[:5], 12345)))                        # one block only
    requests.append(request(102, 1, 1, 0, scramble(speech[:3], 12345)))                        # fewer than five bursts
    requests.append(request(103, 1, 1, 0, scramble(speech[:25], 12345)))                       # more bursts than two blocks
    cracker = SecretCracker(MODELS / "ambe2_ffnn.safetensors", MODELS / "ambe2_hybrid.safetensors")
    expected = [cracker.resolve_key(r.current_key, r.payload, r.burst_count) for r in requests]
    results, events = run_service(tmp_path, requests)
    assert [(r.sequence, r.channel_id, r.session_id) for r in results] == [(r.sequence, r.channel_id, r.session_id) for r in requests]
    assert [(r.resolved_key, r.result_source) for r in results] == [(e.resolved_key, e.result_source) for e in expected]
    assert any(e.result_source == 3 for e in expected) and any(e.result_source == 1 for e in expected) and any(e.result_source == 2 for e in expected) and any(e.result_source == 0 for e in expected)
    states = [e for e in events if e and e.get("event") == "channel_state"]
    assert len(states) == len(requests)
    assert [s["secret_cache_keys"] for s in states] == [list(e.cache_keys[:5]) for e in expected]
    assert any(e and e.get("event") == "service_started" for e in events)
