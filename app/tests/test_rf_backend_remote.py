# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""rf_backend.exe as an RF IQ server's client (core/rf/chanbank/remote_iq_client.c, rf_backend_main.c) against core/rf/remote_iq.py's server.

A capture is served by the Python IQServer and read back by the program through the network; with the sample count as the clock its frames
must be those of the same capture replayed from the file (exactly in float32; 16 bit stays within a hair). Frame servers' frames are relayed."""
import json
import os
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from core.rf.remote_iq import FRAME_FORMAT, IQServer
from ipc.message_schema import FramePacket

APP = Path(__file__).resolve().parents[1]
PROGRAM = APP / "core" / "rf" / "chanbank" / "rf_backend.exe"
if os.environ.get("STD_T98_RF_BACKEND_TEST_EXE"):
    PROGRAM=Path(os.environ["STD_T98_RF_BACKEND_TEST_EXE"])
FOLDER = Path(os.environ.get("STD_T98_IQ_CAPTURE_DIR") or APP.parent / "data" / "iq_capture")
CAPTURE = FOLDER / "20261118_130058.cf32"
TOKEN = "0123456789abcdef0123"
SECONDS = 30
pytestmark = pytest.mark.skipif(not PROGRAM.is_file() or not CAPTURE.is_file() or not Path(str(CAPTURE) + ".json").is_file(),
                                reason="rf_backend.exe or the capture is missing")


def environment(**extra):
    library = Path(sys.prefix) / "Library" / "bin"
    return dict(os.environ, PATH=f"{library}{os.pathsep}{os.environ.get('PATH', '')}", STD_T98_RF_TOKEN=TOKEN, **extra)


def plan_for(tmp_path):
    plan = tmp_path / "plan.json"
    done = subprocess.run([sys.executable, "-B", str(APP / "tools" / "rf_replay_compare.py"), str(CAPTURE), "--write-plan", str(plan)],
                          capture_output=True, text=True, timeout=600)
    assert done.returncode == 0, done.stderr[-1500:]
    return plan, json.loads(plan.read_text(encoding="utf-8"))


def server_metadata(plan, wire_format):
    monitors = plan["monitors"]
    return {"format": wire_format, "sample_rate": plan["frontend"]["input_rate"], "center_freq": monitors["center_hz"],
            "channelizer": {"channel_spacing": 6250, "num_channels": monitors["num_channels"], "pfb_num_channels": plan["frontend"]["nfft"],
                            "resamp2_interp": plan["bank"]["interp"]},
            "demod": {"squelch_threshold": -100.0, "squelch_alpha": 1.0}}


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def frames_of(path):
    data, offset, out = Path(path).read_bytes(), 0, []
    while offset < len(data):
        size, = struct.unpack_from("<I", data, offset)
        out.append(data[offset + 4:offset + 4 + size])
        offset += 4 + size
    return out


def serve_capture(server, rate, seconds, stop):
    """The capture's first seconds, once a client has subscribed, at about three times real time"""
    deadline = time.monotonic() + 60
    while not server.snapshot()["clients"] and time.monotonic() < deadline and not stop.is_set():
        time.sleep(0.02)
    block, started, sent = 40000, time.monotonic(), 0
    with open(CAPTURE, "rb") as source:
        while sent < seconds * rate + 4 * block and not stop.is_set():
            data = source.read(block * 8)
            if not data:
                break
            server.publish(np.frombuffer(data, dtype="<c8"))
            sent += len(data) // 8
            ahead = sent / rate / 3 - (time.monotonic() - started)
            if ahead > 0:
                time.sleep(ahead)


def run_remote(tmp_path, wire_format):
    plan_path, plan = plan_for(tmp_path)
    rate = plan["frontend"]["input_rate"]
    python = tmp_path / "python.bin"
    done = subprocess.run([str(PROGRAM), "--plan", str(plan_path), "--replay", str(CAPTURE), "--seconds", str(SECONDS), "--sample-clock",
                           "--frames-out", str(python)], capture_output=True, text=True, timeout=600, env=environment())
    assert done.returncode == 0, done.stderr
    port = free_port()
    server = IQServer("127.0.0.1", port, server_metadata(plan, wire_format), TOKEN, 2)
    plan["remote"] = {"host": "127.0.0.1", "port": port, "format": wire_format, "sample_rate": rate}
    del plan["sdr"], plan["gain"]
    remote_plan = tmp_path / "remote_plan.json"
    remote_plan.write_text(json.dumps(plan), encoding="utf-8")
    stop = threading.Event()
    feeder = threading.Thread(target=serve_capture, args=(server, rate, SECONDS, stop), daemon=True)
    feeder.start()
    frames = tmp_path / "remote.bin"
    try:
        done = subprocess.run([str(PROGRAM), "--plan", str(remote_plan), "--radio", "--seconds", str(SECONDS), "--sample-clock",
                               "--frames-out", str(frames)], capture_output=True, text=True, timeout=300, env=environment())
    finally:
        stop.set()
        feeder.join(5)
        server.close()
    assert done.returncode == 0, done.stderr
    assert "remote IQ: 127.0.0.1" in done.stdout
    return frames_of(python), frames_of(frames)


def test_float_iq_gives_the_frames_of_the_file(tmp_path):
    want, got = run_remote(tmp_path, "cf32-le")
    assert len(want) > 100
    assert got == want


def test_sixteen_bit_iq_gives_nearly_the_same_frames(tmp_path):
    want, got = run_remote(tmp_path, "cs16-scaled-le")
    assert abs(len(got) - len(want)) <= max(2, len(want) // 25), (len(got), len(want))


def test_a_wrong_token_is_refused(tmp_path):
    plan_path, plan = plan_for(tmp_path)
    port = free_port()
    server = IQServer("127.0.0.1", port, server_metadata(plan, "cf32-le"), "another-token-0123456789", 2)
    plan["remote"] = {"host": "127.0.0.1", "port": port, "format": "cf32-le", "sample_rate": plan["frontend"]["input_rate"]}
    remote_plan = tmp_path / "remote_plan.json"
    remote_plan.write_text(json.dumps(plan), encoding="utf-8")
    try:
        done = subprocess.run([str(PROGRAM), "--plan", str(remote_plan), "--radio", "--seconds", "1", "--frames-out", str(tmp_path / "f.bin")],
                              capture_output=True, text=True, timeout=120, env=environment())
    finally:
        server.close()
    assert done.returncode == 1 and "did not answer" in done.stderr, (done.returncode, done.stderr)


def test_frames_are_relayed(tmp_path):
    port, frame_port = free_port(), free_port()
    metadata = {"format": FRAME_FORMAT, "sample_rate": 800000.0, "center_freq": 351331250.0,
                "channelizer": {"channel_spacing": 6250, "num_channels": 97, "pfb_num_channels": 128, "resamp2_interp": 10},
                "demod": {"squelch_threshold": -100.0, "squelch_alpha": 1.0}}
    server = IQServer("127.0.0.1", port, metadata, TOKEN, 2)
    plan = tmp_path / "relay.json"
    plan.write_text(json.dumps({"version": 1, "relay": {"host": "127.0.0.1", "port": port}}), encoding="utf-8")
    frame_text = [FramePacket(i, 1000 + i, i % 97, 0, np.array([1, -1, 3, -3] * 8, dtype=np.int8)).encode() for i in range(40)]
    process = subprocess.Popen([str(PROGRAM), "--plan", str(plan), "--radio"], env=environment(STD_T98_MULTI_FRAME_SOCKET=f"127.0.0.1:{frame_port}"),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    received = []
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not server.snapshot()["clients"]:
            time.sleep(0.05)
        assert server.snapshot()["clients"] == 1
        with socket.create_connection(("127.0.0.1", frame_port), 5) as reader:
            reader.settimeout(5)
            time.sleep(0.3)
            for payload in frame_text:
                server.send(payload)
            buffer = b""
            while len(received) < len(frame_text):
                buffer += reader.recv(65536)
                while len(buffer) >= 4 and len(buffer) >= 4 + struct.unpack(">I", buffer[:4])[0]:
                    size = struct.unpack(">I", buffer[:4])[0]
                    received.append(buffer[4:4 + size])
                    buffer = buffer[4 + size:]
    finally:
        process.kill()
        server.close()
    assert received == frame_text
