# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The C protocol service loop (native_ui/src/protocol_service.c) against std_t98_multi_protocol_service.ProtocolEngine.

Both get the same frame packets at the same times: traffic frames of calls (their SACCH words, noise up to CRC
failures and known-word reads), sync bursts with their CSM (lookback, combined), noise, flywheel probes, dual
packets with two or three candidates, hard-symbol packets, and a channel of captured RALCWI (reversed polarity)
frames whose noisy copies wait for proof. Every voice burst packet and status text that leaves must be the same
bytes, and the flywheel log the same lines (after the wall-clock stamp)."""
import ctypes
import json
from pathlib import Path

import numpy as np
import pytest

from test_protocol_core import frame_symbols, lib, sacch_word, selection, sync_burst_bits, traffic_bits  # noqa: F401
from core.pipeline.multi_channel_dashboard import ChannelContext  # noqa: F401  (the engine's import)
from ipc.message_schema import (FRAME_FLAG_COMBINED, FRAME_FLAG_DUAL, FRAME_FLAG_FLYWHEEL, FRAME_FLAG_INVERTED,
                                FRAME_FLAG_LOOKBACK, FRAME_FLAG_SOFT_SYMBOLS, FramePacket)
import std_t98_multi_protocol_service as protocol

SEND = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p)
PUBLISH = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p)


def accepts(index):
    """Whether the audio service takes voice burst ``index`` (some are refused: "Traffic (no client)")."""
    return index % 5 != 4


class Side:
    def __init__(self):
        self.voice, self.status = [], []

    def send(self, data):
        self.voice.append(bytes(data))
        return accepts(len(self.voice) - 1)

    def publish(self, channel_id=0, payload_dict=None):
        self.status.append((channel_id, json.dumps(payload_dict or {}, separators=(",", ":"), ensure_ascii=True)))
        return True


class Native(Side):
    def __init__(self, lib, now, log):
        super().__init__()
        vp = ctypes.c_void_p
        lib.pc_service_new.restype = vp
        lib.pc_service_new.argtypes = [SEND, PUBLISH, vp, ctypes.c_double, ctypes.c_char_p]
        lib.pc_service_free.argtypes = [vp]
        lib.pc_service_frame.argtypes = [vp, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_double]
        lib.pc_service_tick.argtypes = [vp, ctypes.c_double]
        self.lib = lib
        self._send = SEND(lambda data, size, _c: int(self.send(ctypes.string_at(data, size))))
        self._publish = PUBLISH(lambda channel, text, size, _c: self.status.append(
            (channel, ctypes.string_at(text, size).decode("ascii"))))
        self.service = lib.pc_service_new(self._send, self._publish, None, now, str(log).encode())

    def frame(self, payload, now):
        return self.lib.pc_service_frame(self.service, payload, len(payload), now)

    def tick(self, now):
        return self.lib.pc_service_tick(self.service, now)

    def close(self):
        self.lib.pc_service_free(self.service)


def captured_ralcwi():
    """The fixture's RALCWI frames as received levels (+-1/+-3, polarity normalized)."""
    entries = json.loads((Path(__file__).parent / "fixtures/ralcwi_ch15_frames.json").read_text(encoding="utf-8"))
    frames = []
    for entry in entries["frames"]:
        bits = np.unpackbits(np.frombuffer(bytes.fromhex(entry["normalized_frame_hex"]), np.uint8))
        frames.append(np.array([1, 3, -1, -3], np.float64)[bits.reshape(-1, 2) @ np.array([2, 1])])
    return frames


class Calls:
    """Per channel: two SACCH words of its call (and one of another radio), a CSM's sync burst."""

    def __init__(self, rng):
        self.rng = rng
        self.words = {channel: [sacch_word(rng) for _ in range(3)] for channel in range(1, 4)}
        self.sync = {channel: sync_burst_bits(rng) for channel in range(1, 4)}
        self.ralcwi = captured_ralcwi()

    def bits(self, channel, kind):
        rng = self.rng
        if kind == "sync":
            if rng.random() < 0.1:
                self.sync[channel] = sync_burst_bits(rng)
            return self.sync[channel]
        if kind == "noise":
            return rng.integers(0, 2, 384).astype(np.uint8)
        words = self.words[channel]
        return traffic_bits(rng, words[2] if rng.random() < 0.05 else words[rng.integers(0, 2)])


def packet(rng, calls, sequence, now_ns, channel):
    noise = float(rng.choice([0.0, 0.0, 0.3, 0.6, 0.9, 1.3]))
    flags = FRAME_FLAG_SOFT_SYMBOLS
    if channel == 4:                         # reversed polarity: captured RALCWI frames, noisy copies fail its checks
        flags |= FRAME_FLAG_INVERTED
        level = calls.ralcwi[rng.integers(0, len(calls.ralcwi))]
        candidates = [-level + rng.normal(0, noise, 192) for _ in range(int(rng.integers(1, 3)))]
        symbols = [np.clip(np.round(c * 16), -127, 127).astype(np.int8) for c in candidates]
        if rng.random() < 0.05:
            flags &= ~FRAME_FLAG_INVERTED      # a stray frame of the other polarity
    else:
        kind = rng.choice(["traffic"] * 14 + ["sync"] * 2 + ["noise"] * 2 + ["probe"] * 2)
        bits = calls.bits(channel, "traffic" if kind == "probe" else kind)
        symbols = [frame_symbols(bits, rng, noise)]
        if kind == "probe":
            flags |= FRAME_FLAG_FLYWHEEL
        elif rng.random() < 0.15:
            symbols += [frame_symbols(bits, rng, noise + 0.5) for _ in range(int(rng.integers(1, 3)))]
        if kind == "sync":
            if rng.random() < 0.2:
                flags |= FRAME_FLAG_LOOKBACK
                now_ns -= int(rng.integers(0, 1_500_000_000))
            if rng.random() < 0.1:
                flags |= FRAME_FLAG_COMBINED
        if rng.random() < 0.08 and len(symbols) == 1:        # hard symbols
            flags &= ~FRAME_FLAG_SOFT_SYMBOLS
            hard = np.where(symbols[0] > 32, 3, np.where(symbols[0] > 0, 1, np.where(symbols[0] > -32, -1, -3)))
            if rng.random() < 0.2:
                hard[rng.integers(0, 192)] = 0         # not a symbol level: no frame_rx_hex
            symbols = [hard.astype(np.int8)]
    if len(symbols) > 1:
        flags |= FRAME_FLAG_DUAL
    missed = int(rng.choice([0, 0, 0, 1, 2, 5]))
    return FramePacket(sequence, now_ns, channel, flags, np.concatenate(symbols), missed).encode()


@pytest.mark.parametrize("seed", range(3))
def test_the_c_service_sends_what_the_python_service_sends(selection, tmp_path, seed):
    rng = np.random.default_rng(seed)
    calls = Calls(rng)
    now = 1_790_000_000.0
    python = Side()
    engine = protocol.ProtocolEngine(python.send, python, now, protocol.FlywheelStats(tmp_path / "python.log"))
    native = Native(selection, now, tmp_path / "c.log")
    try:
        for sequence in range(4000):
            now += float(rng.choice([0.0, 0.0, 0.01, 0.04, 0.08, 0.3, 0.6, 2.5], p=[.3, .2, .15, .15, .1, .05, .03, .02]))
            channel = int(rng.choice([1, 2, 3, 4], p=[.35, .3, .15, .2]))
            payload = packet(rng, calls, sequence, int(now * 1e9) + 12345, channel)
            assert native.frame(payload, now) == engine.frame(payload, now), sequence
            if rng.random() < 0.5:
                assert native.tick(now) == engine.tick(now), sequence
            assert native.status == python.status, sequence
            assert native.voice == python.voice, sequence
        assert len(python.voice) > 500 and len(python.status) > 500
        qualities = [json.loads(p[21:21 + int.from_bytes(p[19:21], "little")]) for p in python.voice]
        assert any(q.get("recovered") for q in qualities)
        assert any(q.get("codec") == "ralcwi" for q in qualities)
        assert any(q.get("sacch", {}).get("KnownMatch") for q in qualities)
        assert any(q.get("sync") for q in qualities)
        assert any("frame_rx_hex" not in q for q in qualities)
    finally:
        native.close()
    python_log = (tmp_path / "python.log").read_text(encoding="utf-8").splitlines()
    c_log = (tmp_path / "c.log").read_text(encoding="utf-8").splitlines()
    assert python_log and [line[20:] for line in c_log] == [line[20:] for line in python_log]


# ---- what the program loads by itself: the RALCWI checks (.npz) and the AMBE FEC (vendor DLL) -------------

APP = Path(__file__).resolve().parents[1]
MODEL = APP / "vendor" / "ralcwi" / "ralcwi_v1.npz"


def check_errors(lib, bits):
    lib.pc_ralcwi_check_errors.argtypes = [ctypes.c_void_p]
    return lib.pc_ralcwi_check_errors(np.ascontiguousarray(bits, np.uint8).ctypes.data)


@pytest.mark.parametrize("kind", ["model", "compressed", "stored", "small"])
def test_the_checks_read_from_the_npz_are_numpys(lib, tmp_path, kind):
    rng = np.random.default_rng(7)
    if kind == "model":
        if not MODEL.is_file():
            pytest.skip("no RALCWI model")
        path = MODEL
        with np.load(MODEL) as z:
            matrix, parity = z["check_matrix"] % 2, z["check_parity"] % 2
    else:
        rows = {"compressed": 96, "stored": 40, "small": 1}[kind]
        matrix = rng.integers(0, 256, (rows, 288)).astype(np.uint8)
        parity = rng.integers(0, 256, rows).astype(np.uint8)
        path = tmp_path / "model.npz"
        (np.savez if kind == "stored" else np.savez_compressed)(path, other=np.arange(1000), check_matrix=matrix,
                                                                check_parity=parity)
        matrix, parity = matrix % 2, parity % 2
    lib.pc_load_ralcwi_checks.argtypes = [ctypes.c_char_p]
    lib.pc_set_ralcwi_checks.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
    try:
        assert lib.pc_load_ralcwi_checks(str(path).encode("utf-8")) == len(parity)
        for _ in range(200):
            bits = rng.integers(0, 2, 384).astype(np.uint8)
            expected = int(((matrix.astype(np.int64) @ bits[96:] + parity) % 2).sum())
            assert check_errors(lib, bits) == expected
    finally:
        lib.pc_set_ralcwi_checks(None, None, 0)


def test_a_damaged_npz_is_refused(lib, tmp_path):
    path = tmp_path / "bad.npz"
    np.savez_compressed(path, check_matrix=np.ones((4, 288), np.uint8), check_parity=np.ones(4, np.uint8))
    data = bytearray(path.read_bytes())
    data[60:90] = bytes(30)
    path.write_bytes(bytes(data))
    lib.pc_load_ralcwi_checks.argtypes = [ctypes.c_char_p]
    assert lib.pc_load_ralcwi_checks(str(path).encode("utf-8")) == -1
    assert lib.pc_load_ralcwi_checks(str(tmp_path / "missing.npz").encode("utf-8")) == -1


def test_the_scores_with_the_loaded_fec_and_checks_are_pythons(lib):
    from core.protocol import dual_select, sacch_known
    dll = APP / "vendor" / "ambe2" / "_ambe2phaseshelf.dll"
    if not dll.is_file() or not MODEL.is_file():
        pytest.skip("no vendor codec")
    lib.pc_load_ambe_fec.argtypes = [ctypes.c_char_p]
    lib.pc_load_ralcwi_checks.argtypes = [ctypes.c_char_p]
    lib.pc_score.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]
    lib.pc_set_ralcwi_checks.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
    rng = np.random.default_rng(3)
    calls = Calls(rng)
    try:
        assert lib.pc_load_ambe_fec(str(dll).encode("utf-8")) == 0
        assert lib.pc_load_ralcwi_checks(str(MODEL).encode("utf-8")) == 96
        for step in range(300):
            inverted = step % 3 == 0
            if inverted:
                level = calls.ralcwi[rng.integers(0, len(calls.ralcwi))]
                symbols = np.clip(np.round((-level + rng.normal(0, rng.choice([0, .3, .8]), 192)) * 16), -127, 127)
            else:
                symbols = frame_symbols(calls.bits(1, "traffic"), rng, rng.choice([0, .4, .9]))
            symbols = np.ascontiguousarray(symbols, np.int8)
            score = (ctypes.c_int * 3)()
            lib.pc_score(symbols.ctypes.data, int(inverted), None, score)
            assert tuple(score) == dual_select._score(symbols, inverted, None), step
    finally:
        lib.pc_set_ralcwi_checks(None, None, 0)
        from test_protocol_core import FEC_CALLBACK
        lib.pc_set_fec.argtypes = [FEC_CALLBACK, ctypes.c_void_p]
        lib.pc_set_fec(FEC_CALLBACK(), None)


# ---- the program: the same voice bursts over the sockets -----------------------------------------------------

def free_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_the_program_sends_the_engines_voice_bursts(tmp_path):
    import os
    import subprocess
    import time
    from ipc.transport import _tcp
    from ipc.message_schema import StatusPacket
    manifest = APP / "core" / "native" / "protocol_service.json"
    if os.name != "nt" or not manifest.is_file():
        pytest.skip("protocol_service.exe not built")
    exe = APP / "core" / "native" / json.loads(manifest.read_text())["library"]
    frame_port, voice_port, status_port = free_port(), free_port(), free_port()
    rng = np.random.default_rng(11)
    calls = Calls(rng)
    now = time.time()
    payloads = [packet(rng, calls, sequence, int(now * 1e9) + 40_000_000 * sequence, int(rng.choice([1, 2, 3, 4])))
                for sequence in range(300)]
    python = Side()
    python.send = lambda data: python.voice.append(bytes(data)) or True
    engine = protocol.ProtocolEngine(python.send, python, now, protocol.FlywheelStats(tmp_path / "python.log"))
    for payload in payloads:
        engine.frame(payload, now)
    assert len(python.voice) > 100

    frames = _tcp.UdsSeqpacketServer(f"127.0.0.1:{frame_port}")
    status = _tcp.UdsSeqpacketReceiver(f"127.0.0.1:{status_port}")
    env = dict(os.environ, STD_T98_MULTI_FRAME_SOCKET=f"127.0.0.1:{frame_port}",
               STD_T98_MULTI_VOICE_SOCKET=f"127.0.0.1:{voice_port}", TEMP=str(tmp_path), TMP=str(tmp_path))
    process = subprocess.Popen([str(exe), "--headless", "--status-socket", f"127.0.0.1:{status_port}",
                                "--app-root", str(APP)], env=env, stderr=subprocess.PIPE)
    voice = None
    try:
        started = StatusPacket.decode(status.recv(timeout_ms=10000))
        assert started.to_dict() == {"event": "service_started", "service": "protocol",
                                     "frame_socket": f"127.0.0.1:{frame_port}",
                                     "voice_socket": f"127.0.0.1:{voice_port}"}
        voice = _tcp.UdsSeqpacketClient(f"127.0.0.1:{voice_port}", retry_interval=0.05, connect_timeout=10)
        deadline = time.monotonic() + 10
        while not frames.send(payloads[0]):          # the program connects to the RF backend's endpoint
            assert time.monotonic() < deadline
            time.sleep(0.02)
        for payload in payloads[1:]:
            assert frames.send(payload)
        received = []
        deadline = time.monotonic() + 20
        while len(received) < len(python.voice) and time.monotonic() < deadline:
            message = voice.try_recv()
            if message is None:
                time.sleep(0.01)
            else:
                received.append(message)
        assert received == python.voice
        events = []
        while (message := status.recv(timeout_ms=200)) is not None:
            events.append(StatusPacket.decode(message).to_dict())
        assert any(e.get("event") == "channel_state" and e.get("rx_status") == "OPEN" for e in events)
    finally:
        process.kill()
        process.wait()
        if voice is not None:
            voice.close()
        frames.close()
        status.close()


def test_the_live_shadow_check_finds_no_difference_and_reports_one(tmp_path):
    """core/protocol/native_shadow.py on the same stream as the comparison above, then with one change."""
    from core.protocol.native_shadow import Shadow
    rng = np.random.default_rng(5)
    calls = Calls(rng)
    now = 1_790_000_000.0
    sent = []

    def voice(data):
        sent.append(data)
        return accepts(len(sent) - 1)
    publisher = Side()
    engine = protocol.ProtocolEngine(voice, publisher, now, protocol.FlywheelStats(tmp_path / "flywheel.log"))
    shadow = Shadow(engine, now, tmp_path / "shadow.log")
    assert shadow.setup["ralcwi_checks"] == 96 and shadow.setup["ambe_fec"]
    for sequence in range(1500):
        now += float(rng.choice([0.0, 0.02, 0.08, 0.6]))
        payload = packet(rng, calls, sequence, int(now * 1e9), int(rng.choice([1, 2, 3, 4])))
        shadow.frame(payload, now, engine.frame(payload, now))
        shadow.tick(now, engine.tick(now))
    assert shadow.counts["differences"] == 0 and shadow.counts["voice"] > 500 and len(sent) == shadow.counts["voice"]
    engine.voice_burst_index += 1          # the Python side numbers its bursts differently from here on
    for sequence in range(1500, 1600):
        now += 0.02
        payload = packet(rng, calls, sequence, int(now * 1e9), 1)
        shadow.frame(payload, now, engine.frame(payload, now))
    assert shadow.counts["differences"] > 0
    assert '"difference": "frame"' in (tmp_path / "shadow.log").read_text(encoding="utf-8")


def test_the_supervisor_starts_the_program_unless_told_not_to(monkeypatch, tmp_path):
    import os
    from core.pipeline import stack_supervisor
    if os.name != "nt" or not (APP / "core" / "native" / "protocol_service.json").is_file():
        pytest.skip("protocol_service.exe not built")
    monkeypatch.setenv(stack_supervisor.NATIVE_PROTOCOL_ENV, "0")
    spec = stack_supervisor.build_process_specs(APP, "python.exe", "127.0.0.1:1", include_backend=False)[0]
    assert spec.name == "protocol" and not spec.native and spec.script_path.name == "std_t98_multi_protocol_service.py"
    monkeypatch.delenv(stack_supervisor.NATIVE_PROTOCOL_ENV)
    spec = stack_supervisor.build_process_specs(APP, "python.exe", "127.0.0.1:1", include_backend=False)[0]
    assert spec.native and spec.python_executable.name.startswith("protocol_service_")
    assert spec.args == ("--headless", "--status-socket", "127.0.0.1:1")
    copy = tmp_path / "core" / "native"          # a build that does not match its manifest is not started
    copy.mkdir(parents=True)
    manifest = json.loads((APP / "core" / "native" / "protocol_service.json").read_text())
    (copy / "protocol_service.json").write_text(json.dumps(manifest))
    (copy / manifest["library"]).write_bytes(b"MZ not the build")
    assert stack_supervisor.native_protocol_program(tmp_path) is None
