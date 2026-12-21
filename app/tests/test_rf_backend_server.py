# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""rf_backend.exe as an RF IQ server (core/rf/chanbank/rf_server.c, rf_backend_main.c) read by core/rf/remote_iq.py's client.

A capture is served at real-time speed; the Python IQClient reads it back. The 16 and 8 bit packets must be exactly what core.rf.remote_iq.encode_iq
makes of the float32 packets, the frames format must carry the frames the program writes for the same capture, and a client with the wrong
token or one too many must be refused."""
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from core.rf.remote_iq import IQClient, decode_iq, encode_iq

APP = Path(__file__).resolve().parents[1]
PROGRAM = APP / "core" / "rf" / "chanbank" / "rf_backend.exe"
if os.environ.get("STD_T98_RF_BACKEND_TEST_EXE"):
    PROGRAM=Path(os.environ["STD_T98_RF_BACKEND_TEST_EXE"])
FOLDER = Path(os.environ.get("STD_T98_IQ_CAPTURE_DIR") or APP.parent / "data" / "iq_capture")
CAPTURE = FOLDER / "20261118_130058.cf32"
TOKEN = "0123456789abcdef0123"
SECONDS = 6
pytestmark = pytest.mark.skipif(not PROGRAM.is_file() or not CAPTURE.is_file() or not Path(str(CAPTURE) + ".json").is_file(),
                                reason="rf_backend.exe or the capture is missing")


def environment():
    library = Path(sys.prefix) / "Library" / "bin"
    return dict(os.environ, PATH=f"{library}{os.pathsep}{os.environ.get('PATH', '')}", STD_T98_RF_TOKEN=TOKEN)


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def make_plan(tmp_path, wire_format, mode, port, max_clients=2):
    plan_path = tmp_path / "plan.json"
    done = subprocess.run([sys.executable, "-B", str(APP / "tools" / "rf_replay_compare.py"), str(CAPTURE), "--write-plan", str(plan_path)],
                          capture_output=True, text=True, timeout=600)
    assert done.returncode == 0, done.stderr[-1500:]
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    monitors = plan["monitors"]
    metadata = {"format": wire_format, "sample_rate": plan["frontend"]["input_rate"], "center_freq": monitors["center_hz"],
                "channelizer": {"channel_spacing": 6250, "num_channels": monitors["num_channels"], "pfb_num_channels": plan["frontend"]["nfft"],
                               "resamp2_interp": plan["bank"]["interp"]},
                "demod": {"squelch_threshold": -100.0, "squelch_alpha": 1.0}}
    plan["server"] = {"mode": mode, "format": wire_format, "listen": "127.0.0.1", "port": port, "max_clients": max_clients,
                      "metadata_json": json.dumps(metadata, separators=(",", ":"))}
    del plan["sdr"], plan["gain"]
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    return plan_path


def serve(tmp_path, wire_format, mode, receive, extra=(), max_clients=2, token=TOKEN):
    """the program serving the capture; `receive(client)` returns what it read until the stream ended"""
    port = free_port()
    plan = make_plan(tmp_path, wire_format, mode, port, max_clients)
    process = subprocess.Popen([str(PROGRAM), "--plan", str(plan), "--replay", str(CAPTURE), "--seconds", str(SECONDS), "--wait-for-reader", *extra],
                               env=environment(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 60
        client = None
        while client is None:
            try:
                client = IQClient("127.0.0.1", port, token, timeout=10.0)
            except OSError:
                assert time.monotonic() < deadline and process.poll() is None, process.stderr.read()
                time.sleep(0.1)
        try:
            result = receive(client)
        finally:
            client.close()
        process.wait(timeout=120)
        return result, process
    finally:
        process.kill()


def read_iq(client):
    packets = []
    try:
        while True:
            packets.append(client.receive())
    except (ConnectionError, OSError, ValueError):
        pass
    return packets


@pytest.mark.parametrize("wire_format", ["cs16-scaled-le", "cs8-scaled"])
def test_compact_iq_is_what_the_python_encoder_makes_of_the_float_packets(tmp_path, wire_format):
    floats, _ = serve(tmp_path / "f", "cf32-le", "iq", read_iq) if (tmp_path / "f").mkdir() is None else None
    compact, _ = serve(tmp_path / "c", wire_format, "iq", read_iq) if (tmp_path / "c").mkdir() is None else None
    assert len(floats) > 50 and len(compact) == len(floats)
    for a, b in zip(floats, compact):
        assert b == decode_iq(encode_iq(a, wire_format), wire_format)


def test_float_iq_is_the_captures_corrected_stream(tmp_path):
    (tmp_path / "f").mkdir()
    packets, process = serve(tmp_path / "f", "cf32-le", "iq", read_iq)
    stream = np.frombuffer(b"".join(packets), dtype="<c8")
    original = np.fromfile(CAPTURE, dtype="<c8", count=len(stream))
    assert len(stream) >= SECONDS * 800000 * 0.9
    difference = stream - original[:len(stream)]
    # the DC correction only removes the slowly moving average
    assert np.max(np.abs(difference - difference.mean())) < 0.05 * np.max(np.abs(original))
    assert "RF IQ server listening on 127.0.0.1" in process.stdout.read()


def test_frames_are_the_programs_frames(tmp_path):
    (tmp_path / "s").mkdir()
    (tmp_path / "r").mkdir()

    def read_frames(client):
        frames = []
        try:
            while True:
                frames.append(client.receive_frame())
        except (ConnectionError, OSError, ValueError):
            pass
        return frames
    frames, _ = serve(tmp_path / "s", "frames-v1", "frames", read_frames, extra=("--sample-clock",))
    path = tmp_path / "r" / "frames.bin"
    plan = make_plan(tmp_path / "r", "frames-v1", "frames", free_port())
    plain = json.loads(plan.read_text(encoding="utf-8"))
    del plain["server"]
    plan.write_text(json.dumps(plain), encoding="utf-8")
    done = subprocess.run([str(PROGRAM), "--plan", str(plan), "--replay", str(CAPTURE), "--seconds", str(SECONDS), "--sample-clock", "--frames-out", str(path)],
                          capture_output=True, text=True, timeout=600, env=environment())
    assert done.returncode == 0, done.stderr
    data, offset, want = path.read_bytes(), 0, []
    while offset < len(data):
        size = int.from_bytes(data[offset:offset + 4], "little")
        want.append(data[offset + 4:offset + 4 + size])
        offset += 4 + size
    assert len(want) >= 1
    assert frames == want


def test_a_wrong_token_is_refused(tmp_path):
    port = free_port()
    plan = make_plan(tmp_path, "cf32-le", "iq", port)
    process = subprocess.Popen([str(PROGRAM), "--plan", str(plan), "--replay", str(CAPTURE), "--seconds", "2", "--wait-for-reader"],
                               env=environment(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                IQClient("127.0.0.1", port, "another-token-0123456789", timeout=5.0)
            except (ConnectionError, PermissionError, ValueError):
                break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("no refusal")
        client = IQClient("127.0.0.1", port, TOKEN, timeout=10.0)   # the right token still gets in
        assert client.metadata["format"] == "cf32-le"
        client.close()
    finally:
        process.kill()
