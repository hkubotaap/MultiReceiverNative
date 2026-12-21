# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""rf_backend.exe (core/rf/chanbank/rf_backend_main.c) against the Python RF backend on IQ captures.

tools/rf_replay_compare.py builds the backend from a capture's recorded arguments and writes its pipeline plan;
the program runs the capture through the C front end, channel bank and correlator from that plan alone, with
the sample count as the clock; its frame packets and status texts must be the Python backend's, byte for byte.
The captures live in data/iq_capture (or STD_T98_IQ_CAPTURE_DIR); run with the bundled Python (FFTW)."""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

APP = Path(__file__).resolve().parents[1]
PROGRAM = APP / "core" / "rf" / "chanbank" / "rf_backend.exe"
if os.environ.get("STD_T98_RF_BACKEND_TEST_EXE"):
    PROGRAM = Path(os.environ["STD_T98_RF_BACKEND_TEST_EXE"])
FOLDER = Path(os.environ.get("STD_T98_IQ_CAPTURE_DIR") or APP.parent / "data" / "iq_capture")
CAPTURES = [FOLDER / name for name in ("20261118_130058.cf32", "20261117_104504.cf32")]


def _tool(*args):
    result = subprocess.run([sys.executable, "-B", str(APP / "tools" / "rf_replay_compare.py"), *map(str, args)],
                            capture_output=True, text=True, timeout=600, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    assert result.returncode == 0, result.stderr[-2000:]
    return result.stdout.strip().splitlines()[-1]


@pytest.mark.parametrize("capture", CAPTURES, ids=lambda path: path.name[:15])
def test_the_program_sends_the_python_backends_frames(capture, tmp_path):
    if os.name != "nt" or not PROGRAM.is_file():
        pytest.skip("rf_backend.exe not built")
    if not capture.is_file() or not Path(str(capture) + ".json").is_file():
        pytest.skip("capture not here")
    plan = tmp_path / "plan.json"
    _tool(capture, "--write-plan", plan)
    python = json.loads(_tool(capture, 30, "--json"))
    frames, status = tmp_path / "frames.bin", tmp_path / "status.txt"
    dll_dir = Path(sys.prefix) / "Library" / "bin"            # fftw3f.dll
    environment = dict(os.environ, PATH=f"{dll_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    result = subprocess.run([str(PROGRAM), "--plan", str(plan), "--replay", str(capture), "--seconds", "30",
                             "--sample-clock", "--frames-out", str(frames), "--status-out", str(status)],
                            capture_output=True, text=True, timeout=600, env=environment)
    assert result.returncode == 0, result.stderr
    assert hashlib.sha256(frames.read_bytes()).hexdigest() == python["frames_digest"]
    digest, count = hashlib.sha256(), 0
    for line in status.read_text(encoding="utf-8").splitlines():
        channel, text = line.split("\t", 1)
        digest.update(json.dumps([int(channel), json.loads(text)], ensure_ascii=True, separators=(",", ":")).encode())
        count += 1
    assert (count, digest.hexdigest()) == (python["statuses"], python["statuses_digest"])
    assert python["frames"] > 300


def _program_environment():
    dll_dir = Path(sys.prefix) / "Library" / "bin"
    return dict(os.environ, PATH=f"{dll_dir}{os.pathsep}{os.environ.get('PATH', '')}")


def _free_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_the_program_sends_frames_and_status_over_the_sockets(tmp_path):
    """The frame endpoint (a push server, as the Python backend's) and the status socket carry the same packets."""
    import time
    from ipc.message_schema import StatusPacket
    from ipc.transport import _tcp
    capture = CAPTURES[1]
    if os.name != "nt" or not PROGRAM.is_file() or not capture.is_file():
        pytest.skip("rf_backend.exe or the capture not here")
    plan = tmp_path / "plan.json"
    _tool(capture, "--write-plan", plan)
    files = tmp_path / "frames.bin"
    subprocess.run([str(PROGRAM), "--plan", str(plan), "--replay", str(capture), "--seconds", "10", "--sample-clock",
                    "--frames-out", str(files)], check=True, capture_output=True, timeout=600, env=_program_environment())
    expected = files.read_bytes()
    frame_port, status_port = _free_port(), _free_port()
    status = _tcp.UdsSeqpacketReceiver(f"127.0.0.1:{status_port}")
    environment = dict(_program_environment(), STD_T98_MULTI_FRAME_SOCKET=f"127.0.0.1:{frame_port}")
    process = subprocess.Popen([str(PROGRAM), "--plan", str(plan), "--replay", str(capture), "--seconds", "10",
                                "--sample-clock", "--wait-for-reader", "--status-socket", f"127.0.0.1:{status_port}"],
                               env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    client = None
    try:
        client = _tcp.UdsSeqpacketClient(f"127.0.0.1:{frame_port}", retry_interval=0.05, connect_timeout=10)
        received, texts = bytearray(), []
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            while (text := status.recv(timeout_ms=0)) is not None:
                texts.append(StatusPacket.decode(text))
            message = client.try_recv()
            if message is None:
                if process.poll() is not None and len(received) >= len(expected):
                    break
                time.sleep(0.01)
                continue
            received += len(message).to_bytes(4, "little") + message
        assert process.wait(timeout=60) == 0
        assert bytes(received) == expected and len(expected) > 1000
        while (message := status.recv(timeout_ms=300)) is not None:
            texts.append(StatusPacket.decode(message))
        assert texts and all(packet.source == 5 for packet in texts)
        assert any(packet.to_dict().get("event") == "service_metrics" for packet in texts)
    finally:
        process.kill()
        if client is not None:
            client.close()
        status.close()


def test_the_program_reads_the_radio(tmp_path):
    """--radio opens the radio from the plan's "sdr" block (here sdrio's synthetic test device) and streams."""
    capture = CAPTURES[1]
    if os.name != "nt" or not PROGRAM.is_file() or not capture.is_file():
        pytest.skip("rf_backend.exe or the capture not here")
    plan_path = tmp_path / "plan.json"
    _tool(capture, "--write-plan", plan_path)
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    assert {"driver", "serial", "index", "frequency", "tuner_gain", "agc"} <= set(plan["sdr"])
    plan["sdr"] = dict(plan["sdr"], driver="test", serial="", index=0, sample_rate=plan["frontend"]["input_rate"],
                       bandwidth=None, hackrf=None)
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    result = subprocess.run([str(PROGRAM), "--plan", str(plan_path), "--radio", "--seconds", "2",
                             "--frames-out", str(tmp_path / "frames.bin"), "--app-root", str(APP)],
                            capture_output=True, text=True, timeout=60, env=_program_environment())
    assert result.returncode == 0, result.stderr
    assert "radio: driver=" in result.stdout and result.stdout.strip().splitlines()[-1].startswith("2.0")


def test_the_program_runs_the_gain_control_on_the_radio(tmp_path):
    """--radio with the plan's "gain" block: run_auto_gain's 1 s gain_state texts (as json.dumps writes them) on
    the status socket, the auto gain stepping on sdrio's synthetic test device, steps in the gain log."""
    import time
    from ipc.message_schema import StatusPacket
    from ipc.transport import _tcp
    capture = CAPTURES[1]
    if os.name != "nt" or not PROGRAM.is_file() or not capture.is_file():
        pytest.skip("rf_backend.exe or the capture not here")
    plan_path = tmp_path / "plan.json"
    _tool(capture, "--write-plan", plan_path)
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    plan["sdr"] = dict(plan["sdr"], driver="test", serial="", index=0, sample_rate=plan["frontend"]["input_rate"],
                       bandwidth=None, hackrf=None, tuner_gain=40.0)
    plan["gain"] = dict(plan["gain"], auto=True, hw_agc=False, has_agc=False, hackrf=False, current_gain=40.0,
                        reference_gain=40.0, base_squelch=-60.0, call_hold=False, ceiling_db=None, counted_channels=None)
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    status_port = _free_port()
    status = _tcp.UdsSeqpacketReceiver(f"127.0.0.1:{status_port}")
    log = tmp_path / "gain.log"
    environment = dict(_program_environment(), STD_T98_GAIN_LOG=str(log),
                       STD_T98_MULTI_FRAME_SOCKET=f"127.0.0.1:{_free_port()}")
    process = subprocess.Popen([str(PROGRAM), "--plan", str(plan_path), "--radio", "--seconds", "8",
                                "--status-socket", f"127.0.0.1:{status_port}", "--app-root", str(APP)],
                               env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    states = []
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and process.poll() is None:
            message = status.recv(timeout_ms=200)
            if message is not None:
                packet = StatusPacket.decode(message)
                if b"gain_state" in packet.payload:
                    states.append(packet.payload)
        while (message := status.recv(timeout_ms=300)) is not None:
            packet = StatusPacket.decode(message)
            if b"gain_state" in packet.payload:
                states.append(packet.payload)
        assert process.wait(timeout=10) == 0, process.stderr.read()
    finally:
        process.kill()
        status.close()
    assert len(states) >= 5
    for payload in states:     # every text exactly as StatusPacket.from_dict writes the same dict
        assert json.dumps(json.loads(payload), separators=(",", ":"), ensure_ascii=True).encode() == payload
    parsed = [json.loads(p)["gain_state"] for p in states]
    assert [s["seq"] for s in parsed] == list(range(1, len(parsed) + 1))
    assert list(parsed[0]) == ["seq", "rms_dbfs", "clip", "gain_db", "step_db", "auto", "hw_agc", "hackrf", "decision",
                               "quiet", "restore_to", "squelch_db", "call", "call_hold", "ceiling_db"]
    assert all(s["auto"] and s["decision"] is not None for s in parsed)
    print([(s["decision"], s["gain_db"], s["squelch_db"]) for s in parsed])


def test_the_program_publishes_the_monitors(tmp_path):
    """With --status-socket the program runs the spectrum, unknown-signal and frequency-error monitors on the
    corrected stream (their numbers: test_rf_monitors_native.py): a spectrum every 0.1 s that spectrum.decode
    reads, with the samples processed and the time; the frequency error every 5 s once channels carry calls;
    the unknown-signal marks at least every second."""
    import time
    from core.rf.spectrum import decode
    from ipc.message_schema import StatusPacket
    from ipc.transport import _tcp
    capture = CAPTURES[0]
    if os.name != "nt" or not PROGRAM.is_file() or not capture.is_file():
        pytest.skip("rf_backend.exe or the capture not here")
    plan_path = tmp_path / "plan.json"
    _tool(capture, "--write-plan", plan_path)
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    assert plan["monitors"]["spectrum"] and plan["monitors"]["freq_error"]
    status_port = _free_port()
    status = _tcp.UdsSeqpacketReceiver(f"127.0.0.1:{status_port}")
    process = subprocess.Popen([str(PROGRAM), "--plan", str(plan_path), "--replay", str(capture), "--seconds", "30",
                                "--sample-clock", "--frames-out", str(tmp_path / "frames.bin"),
                                "--status-socket", f"127.0.0.1:{status_port}"],
                               env=_program_environment(), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    texts = []
    try:
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline and process.poll() is None:
            message = status.recv(timeout_ms=100)
            if message is not None:
                texts.append(StatusPacket.decode(message).to_dict())
        while (message := status.recv(timeout_ms=500)) is not None:
            texts.append(StatusPacket.decode(message).to_dict())
        assert process.wait(timeout=10) == 0
    finally:
        process.kill()
        status.close()
    spectra = [t["spectrum"] for t in texts if "spectrum" in t]
    errors = [t["freq_error"] for t in texts if "freq_error" in t]
    marks = [t["unknown_signals"] for t in texts if "unknown_signals" in t]
    # One every 0.1 s of the batches' clock: the next one is due at now + 0.1, which with 0.05 s batches and
    # float sums sometimes falls just after a batch (then 0.15 s), as in the Python backend. The status socket
    # may drop texts the reader has not taken (try_send): the sequence numbers show what was produced.
    assert 150 <= len(spectra) <= 301 and 200 <= spectra[-1]["seq"] <= 300
    rate = plan["frontend"]["input_rate"]
    for state in spectra:
        db, center, sample_rate = decode(state)
        assert len(db) == 4096 and sample_rate == plan["monitors"]["rate"] and center == plan["monitors"]["center_hz"]
        assert -200 < float(np.median(db)) < 0
    assert all(b["seq"] > a["seq"] for a, b in zip(spectra, spectra[1:]))
    assert all(0.1 * (b["seq"] - a["seq"]) - 1e-6 <= b["t"] - a["t"] <= 0.15 * (b["seq"] - a["seq"]) + 1e-6
               for a, b in zip(spectra, spectra[1:]))
    assert spectra[-1]["count"] <= 30 * rate and spectra[-1]["squelch_db"] == plan["bank"]["squelch_db"]
    assert 1 <= len(errors) <= 6 and all(e["channels"] >= 1 and abs(e["estimate_hz"]) < 3000 for e in errors)
    assert 10 <= len(marks)


def test_the_program_takes_control_commands_and_draws_eyes(tmp_path):
    """--control-socket: the program connects to the supervisor's control endpoint; アイパターン channels sent there
    come back as eye images (zlib data in stored blocks) that eye_pattern.decode_payload reads; malformed and
    not-yet-supported commands are reported, not fatal."""
    import struct
    import time
    from core.rf.eye_pattern import decode_payload
    from ipc.message_schema import ControlEyeChannelsPacket, ControlSquelchPacket, StatusPacket
    from ipc.transport import _tcp
    capture = CAPTURES[0]
    if os.name != "nt" or not PROGRAM.is_file() or not capture.is_file():
        pytest.skip("rf_backend.exe or the capture not here")
    plan_path = tmp_path / "plan.json"
    _tool(capture, "--write-plan", plan_path)
    python = json.loads(_tool(capture, 30, "--json"))
    assert python["frames"]
    status_port, control_port = _free_port(), _free_port()
    status = _tcp.UdsSeqpacketReceiver(f"127.0.0.1:{status_port}")
    control = _tcp.UdsSeqpacketServer(f"127.0.0.1:{control_port}")
    process = subprocess.Popen([str(PROGRAM), "--plan", str(plan_path), "--replay", str(capture), "--seconds", "30",
                                "--frames-out", str(tmp_path / "frames.bin"), "--status-socket", f"127.0.0.1:{status_port}",
                                "--control-socket", f"127.0.0.1:{control_port}"],
                               env=_program_environment(), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    texts = []
    try:
        deadline = time.monotonic() + 20
        while not control.send(ControlEyeChannelsPacket(tuple(range(97)), True).encode()):
            assert time.monotonic() < deadline
            time.sleep(0.01)
        control.send(ControlSquelchPacket(-40.0).encode())
        control.send(struct.pack("<HHB", 1, 13, 0))          # a malformed band command
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline and process.poll() is None:
            message = status.recv(timeout_ms=100)
            if message is not None:
                texts.append(StatusPacket.decode(message))
        assert process.wait(timeout=10) == 0
        errors = process.stderr.read().decode()
    finally:
        process.kill()
        control.close()
        status.close()
    eyes = [packet for packet in texts if b'"eye"' in packet.payload]
    assert len(eyes) > 20
    for packet in eyes:
        decoded = decode_payload(packet.to_dict()["eye"])
        assert decoded is not None and decoded[0].shape == (64, 96) and 0 <= packet.channel_id < 97
        assert 0 <= decoded[1]["open"] <= 100 and decoded[1]["range"] == 4.5
    assert "Invalid band control packet" in errors        # reported, the program goes on


def test_the_program_switches_band_and_records_iq(tmp_path):
    """The control socket's band switch (retune, channel map, correlator reset: the spectrum moves to the new
    centre) and IQ capture (the stream before the DC correction for the asked seconds, with path.json, under a
    non-ASCII path, announced recording / done) on sdrio's synthetic test device."""
    import time
    from ipc.message_schema import ControlBandPacket, ControlIqCapturePacket, StatusPacket
    from ipc.transport import _tcp
    capture = CAPTURES[1]
    if os.name != "nt" or not PROGRAM.is_file() or not capture.is_file():
        pytest.skip("rf_backend.exe or the capture not here")
    plan_path = tmp_path / "plan.json"
    _tool(capture, "--write-plan", plan_path)
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    rate = plan["frontend"]["input_rate"]
    plan["sdr"] = dict(plan["sdr"], driver="test", serial="", index=0, sample_rate=rate, bandwidth=None, hackrf=None)
    plan["gain"] = dict(plan["gain"], auto=False)
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    status_port, control_port = _free_port(), _free_port()
    status = _tcp.UdsSeqpacketReceiver(f"127.0.0.1:{status_port}")
    control = _tcp.UdsSeqpacketServer(f"127.0.0.1:{control_port}")
    environment = dict(_program_environment(), STD_T98_MULTI_FRAME_SOCKET=f"127.0.0.1:{_free_port()}")
    process = subprocess.Popen([str(PROGRAM), "--plan", str(plan_path), "--radio", "--seconds", "6",
                                "--status-socket", f"127.0.0.1:{status_port}", "--control-socket",
                                f"127.0.0.1:{control_port}", "--app-root", str(APP)],
                               env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    target = tmp_path / "録音" / "cap.cf32"
    new_center = plan["monitors"]["rf_freq"] + 20 * plan["monitors"]["spacing"]
    texts = []
    try:
        deadline = time.monotonic() + 20
        while not control.send(ControlBandPacket(new_center, 61).encode()):
            assert time.monotonic() < deadline
            time.sleep(0.01)
        control.send(ControlIqCapturePacket(1.0, str(target)).encode())
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and process.poll() is None:
            message = status.recv(timeout_ms=100)
            if message is not None:
                texts.append(StatusPacket.decode(message).to_dict())
        while (message := status.recv(timeout_ms=300)) is not None:
            texts.append(StatusPacket.decode(message).to_dict())
        assert process.wait(timeout=10) == 0
        output = process.stdout.read().decode()
    finally:
        process.kill()
        control.close()
        status.close()
    assert f"Band switched: {new_center / 1e6:.5f} MHz, 61 ch" in output
    centers = [t["spectrum"]["center_hz"] for t in texts if "spectrum" in t]
    assert centers[-1] == new_center + plan["monitors"]["freq_offset"]
    states = [t["iq_capture"] for t in texts if "iq_capture" in t]
    assert [s["state"] for s in states] == ["recording", "done"] and states[0]["path"] == str(target)
    size = target.stat().st_size
    assert states[1]["bytes"] == size and abs(size / 8 / rate - 1.0) < 0.3
    meta = json.loads(Path(str(target) + ".json").read_text(encoding="utf-8"))
    assert meta["sample_rate"] == rate and meta["center_hz"] == new_center and meta["num_channels"] == 61
    assert meta["replay"].endswith("--replay cap.cf32")
