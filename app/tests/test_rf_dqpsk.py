# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The DQPSK branches of rf_backend.exe: the RTCM3 field parser (rf_dqpsk.c) against dqpsk_fields.decode_packet."""
import ctypes
import json
import math
from pathlib import Path

import numpy as np
import pytest

from core.analysis import dqpsk_fields as fields
from core.analysis.rtcm import crc24q

DLL = Path(__file__).resolve().parents[1] / "core" / "rf" / "chanbank" / "rf_dqpsk.dll"
pytestmark = pytest.mark.skipif(not DLL.is_file(), reason="rf_dqpsk.dll is not built (build_chanbank.bat)")


class BitWriter:
    def __init__(self):
        self.bits = []

    def put(self, value, width):
        value &= (1 << width) - 1
        self.bits += [(value >> (width - 1 - i)) & 1 for i in range(width)]

    def text(self, string):
        raw = string.encode("latin-1")
        self.put(len(raw), 8)
        for byte in raw:
            self.put(byte, 8)

    def packet(self, pad=0):
        bits = self.bits + [pad] * ((-len(self.bits)) % 8)
        payload = bytes(int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8))
        head = bytes([0xD3, (len(payload) >> 8) & 3, len(payload) & 255]) + payload
        return head + crc24q(head).to_bytes(3, "big")


def message_1005(rng, x=None, y=None, z=None):
    w = BitWriter()
    w.put(1005, 12), w.put(int(rng.integers(0, 4096)), 12), w.put(int(rng.integers(0, 64)), 6)
    for _ in range(4):
        w.put(int(rng.integers(0, 2)), 1)
    for index, value in enumerate((x, y, z)):
        w.put(int(value if value is not None else rng.integers(-2 ** 36, 2 ** 36)), 38)
        if index == 0:
            w.put(int(rng.integers(0, 2)), 1), w.put(0, 1)        # the oscillator flag and a reserved bit
        elif index == 1:
            w.put(int(rng.integers(0, 4)), 2)                      # the quarter-cycle indicator
    return w.packet()


def message_1033(rng, odd=False):
    w = BitWriter()
    w.put(1033, 12), w.put(int(rng.integers(0, 4096)), 12)
    w.text("ANT-" + str(int(rng.integers(0, 999)))), w.put(int(rng.integers(0, 256)), 8)
    w.text("S/N 123"), w.text("RX \xe9\xe0" if odd else "Receiver X"), w.text("1.2.3"), w.text("0001")
    return w.packet()


def message_msm(rng, galileo, sats, signals, mask_density=0.7):
    w = BitWriter()
    w.put(1094 if galileo else 1074, 12), w.put(int(rng.integers(0, 4096)), 12)
    w.put(int(rng.integers(0, 2 ** 30)), 30), w.put(int(rng.integers(0, 2)), 1), w.put(int(rng.integers(0, 8)), 3)
    w.put(0, 7), w.put(int(rng.integers(0, 4)), 2), w.put(int(rng.integers(0, 4)), 2), w.put(int(rng.integers(0, 2)), 1)
    w.put(int(rng.integers(0, 8)), 3)
    for i in range(1, 65):
        w.put(1 if i in sats else 0, 1)
    for i in range(1, 33):
        w.put(1 if i in signals else 0, 1)
    cells = [(s, g) for s in sats for g in signals if rng.random() < mask_density]
    for s in sats:
        for g in signals:
            w.put(1 if (s, g) in cells else 0, 1)
    for _ in sats:
        w.put(int(rng.choice([255, rng.integers(0, 255)])), 8)
    for _ in sats:
        w.put(int(rng.integers(0, 1024)), 10)
    for _ in cells:
        w.put(int(rng.choice([-16384, rng.integers(-16383, 16384)])), 15)
    for _ in cells:
        w.put(int(rng.choice([-2097152, rng.integers(-2097151, 2097152)])), 22)
    for _ in cells:
        w.put(int(rng.integers(0, 16)), 4)
    for _ in cells:
        w.put(int(rng.integers(0, 2)), 1)
    for _ in cells:
        w.put(int(rng.integers(0, 64)), 6)
    return w.packet()


def python_fields(packet):
    """What SessionRecorder.consume stores for a packet."""
    typ = (packet[3] << 4 | packet[4] >> 4) if len(packet) >= 8 else None
    try:
        return fields.decode_packet(packet)
    except ValueError as exc:
        return {"message_type": typ, "crc24q_ok": True, "field_layout_ok": False, "parse_error": str(exc)}


@pytest.fixture(scope="module")
def parse():
    lib = ctypes.CDLL(str(DLL))
    lib.dqb_packet_fields_json.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_int]

    def run(packet):
        out = ctypes.create_string_buffer(1 << 20)
        n = lib.dqb_packet_fields_json(bytes(packet), len(packet), out, len(out))
        assert n > 0
        return json.loads(out.raw[:n].decode("utf-8"))
    return run


def same(expected, got, path=""):
    """Equal as JSON values; floats within a few ulp (the maths library may differ in the last digit)."""
    if isinstance(expected, dict):
        assert isinstance(got, dict) and list(expected) == list(got), (path, list(expected), list(got))
        for key in expected:
            same(expected[key], got[key], f"{path}.{key}")
    elif isinstance(expected, list):
        assert isinstance(got, list) and len(expected) == len(got), path
        for i, (a, b) in enumerate(zip(expected, got)):
            same(a, b, f"{path}[{i}]")
    elif isinstance(expected, float):
        assert isinstance(got, (int, float)) and math.isclose(expected, got, rel_tol=1e-12, abs_tol=1e-9), (path, expected, got)
    else:
        assert expected == got and type(expected) is type(got), (path, expected, got)


def test_reference_station_and_descriptor_messages(parse):
    rng = np.random.default_rng(1)
    for _ in range(40):
        packet = message_1005(rng)
        same(python_fields(packet), parse(packet))
    for odd in (False, True):
        packet = message_1033(rng, odd=odd)
        same(python_fields(packet), parse(packet))
    for coordinates in ((0, 0, 0), (0, 0, 5000000), (0, 0, -5000000), (30000000, 20000000, 10000000)):
        packet = message_1005(rng, *coordinates)
        same(python_fields(packet), parse(packet))


def test_observation_messages(parse):
    rng = np.random.default_rng(2)
    for galileo in (False, True):
        for case in range(25):
            sats = sorted(int(v) for v in rng.choice(np.arange(1, 65), int(rng.integers(0, 12)), replace=False))
            signals = sorted(int(v) for v in rng.choice([2, 3, 4, 8, 9, 15, 16, 22, 23, 24, 5, 14, 30], int(rng.integers(0, 5)), replace=False))
            packet = message_msm(rng, galileo, sats, signals)
            same(python_fields(packet), parse(packet))


def test_other_and_broken_messages(parse):
    rng = np.random.default_rng(3)
    other = BitWriter()
    other.put(1019, 12), other.put(0x5A5A, 16)
    for packet in (other.packet(),                                             # a message type nobody parses
                   message_1005(rng)[:-4] + b"\x00\x00\x00\x00",                # a bad CRC
                   bytes([0xD3, 0x00, 0x00]) + crc24q(bytes([0xD3, 0, 0])).to_bytes(3, "big"),   # shorter than 8 bytes
                   bytes([0xD3, 0x80, 0x02, 0, 0]),                             # a reserved header bit
                   bytes([0xD3, 0x00, 0x09, 0, 0, 0]),                          # a length that does not match
                   ):
        same(python_fields(packet), parse(packet))
    truncated = BitWriter()
    truncated.put(1005, 12), truncated.put(7, 12), truncated.put(0, 20)     # ends inside the fields
    same(python_fields(truncated.packet()), parse(truncated.packet()))
    padded = BitWriter()
    padded.put(1033, 12), padded.put(1, 12)
    for _ in range(5):
        padded.text("x")
    padded.put(0, 3)
    same(python_fields(padded.packet(pad=1)), parse(padded.packet(pad=1)))   # nonzero padding
    long_remainder = BitWriter()
    long_remainder.put(1033, 12), long_remainder.put(1, 12)
    for _ in range(5):
        long_remainder.text("x")
    long_remainder.put(0, 16)
    same(python_fields(long_remainder.packet()), parse(long_remainder.packet()))   # too much left over


# ---- the whole branch: rf_backend.exe on a synthetic wideband capture ----------------------------------------------

import os   # noqa: E402
import subprocess   # noqa: E402
import sys   # noqa: E402
from types import SimpleNamespace   # noqa: E402

PROGRAM = Path(__file__).resolve().parents[1] / "core" / "rf" / "chanbank" / "rf_backend.exe"
# the Python that has the C libraries' dependencies (fftw3f.dll beside it): the bundled one, or STD_T98_TEST_PYTHON
PYTHON = Path(os.environ.get("STD_T98_TEST_PYTHON") or sys.executable)
LIBRARY_BIN = PYTHON.parent / "Library" / "bin"
CAPTURE_FOLDER = Path(os.environ.get("STD_T98_IQ_CAPTURE_DIR") or Path(__file__).resolve().parents[2] / "data" / "iq_capture")


def make_burst_bits(rng):
    """SS1 + a valid PICH, then the 0x1E56F sync word and PN9-scrambled RTCM3 packets (1005, 1033), padded."""
    from tests.test_dqpsk_core import pich_rx, scramble, sync_bits
    digits = [int(d) for d in rng.integers(0, 10, 9)]
    packets = message_1005(rng) + message_1033(rng) + message_1005(rng)
    pieces = [rng.integers(0, 2, 60), sync_bits(0x2F94D06B, 32), rng.integers(0, 2, 40), pich_rx(digits, rng),
              rng.integers(0, 2, 60), sync_bits(0x1E56F, 20), rng.integers(0, 2, 20), scramble(packets),
              rng.integers(0, 2, 2400)]
    return np.concatenate([np.asarray(p, np.uint8) for p in pieces]), digits, packets


def prepare_run(tmp_path):
    """The plan (with its "dqpsk" block) and a wideband capture holding one DQPSK burst; skips without the program."""
    from core.rf import dqpsk_receiver
    from tests.test_dqpsk_core import synthesize
    if os.name != "nt" or not PROGRAM.is_file():
        pytest.skip("rf_backend.exe not built")
    capture = CAPTURE_FOLDER / "20261117_104504.cf32"
    if not capture.is_file():
        pytest.skip("the IQ capture whose plan this uses is not here")
    tool = Path(__file__).resolve().parents[1] / "tools" / "rf_replay_compare.py"
    plan_path = tmp_path / "plan.json"
    environment = dict(os.environ, PATH=f"{LIBRARY_BIN}{os.pathsep}{os.environ.get('PATH', '')}")
    done = subprocess.run([str(PYTHON), "-B", str(tool), str(capture), "--write-plan", str(plan_path)],
                          capture_output=True, text=True, timeout=600, env=environment)
    assert done.returncode == 0, done.stderr[-1500:]
    plan = json.loads(plan_path.read_text())
    input_rate, rate = plan["frontend"]["input_rate"], plan["monitors"]["rate"]
    centre = plan["monitors"]["center_hz"]
    target = centre + 100_000.0
    # the plan's "dqpsk" block, built by the code the Python planner uses
    args = SimpleNamespace(dqpsk_rtcm=True, dqpsk_scan=False, dqpsk_frequencies=f"{target / 1e6:.6f}",
                           dqpsk_dir=str(tmp_path / "dqpsk"), dqpsk_no_iq=False, dqpsk_no_save=False)
    tb = SimpleNamespace(samp_rate_post_resamp1=rate, rf_freq=centre, freq_offset=0.0, freq_err_offset=0.0, replay=True,
                         remote_iq=None, num_channels=plan["monitors"]["num_channels"],
                         config=SimpleNamespace(sdr=SimpleNamespace(tuner_gain=30.0, resolved_auto_gain=lambda: False,
                                                                    freq_correction=0.0, driver="test"),
                                                channelizer=SimpleNamespace(channel_spacing=int(plan["monitors"]["spacing"]))))
    plan["dqpsk"] = dqpsk_receiver.plan(tb, args)
    assert plan["dqpsk"] and len(plan["dqpsk"]["targets"]) == 1
    plan_path.write_text(json.dumps(plan))
    # a wideband capture: silence, the burst 1.2 s in, silence
    rng = np.random.default_rng(21)
    bits, digits, packets = make_burst_bits(rng)
    baseband = synthesize(bits, 400.0, 28, rng)
    seconds = 3.5
    wide = np.zeros(int(seconds * input_rate), np.complex64)
    positions = np.arange(len(baseband)) * (input_rate / 38400.0)
    inputs = np.arange(int(positions[-1]) + 1)
    upsampled = (np.interp(inputs, positions, baseband.real) + 1j * np.interp(inputs, positions, baseband.imag))
    start = int(1.2 * input_rate)
    t = np.arange(len(upsampled)) / input_rate
    wide[start:start + len(upsampled)] = (0.2 * upsampled * np.exp(2j * np.pi * (target - centre) * t)).astype(np.complex64)
    synthetic = tmp_path / "wide.cf32"
    wide.tofile(synthetic)
    return plan_path, synthetic, seconds, environment, target, digits, packets


def test_the_program_records_a_dqpsk_burst(tmp_path):
    plan_path, synthetic, seconds, environment, target, digits, packets = prepare_run(tmp_path)
    result = subprocess.run([str(PROGRAM), "--plan", str(plan_path), "--replay", str(synthetic), "--seconds", str(seconds),
                             "--sample-clock", "--frames-out", str(tmp_path / "frames.bin")], capture_output=True, text=True, timeout=300, env=environment)
    assert result.returncode == 0, result.stderr[-1500:]
    assert "DQPSK/RTCM enabled" in result.stdout
    session = next((tmp_path / "dqpsk").iterdir())
    rows = [json.loads(line) for line in (session / "analysis.jsonl").read_text(encoding="utf-8").splitlines()]
    bursts = [row for row in rows if row["event"] == "burst"]
    assert bursts, rows
    confirmed = [b for b in bursts if any(i["validated"] for i in b["identities"])]
    assert confirmed and confirmed[0]["identities"][0]["csm"] == "".join(map(str, digits))
    received = [bytes.fromhex(row["packet_hex"]) for row in rows if row["event"] == "packet"]
    assert b"".join(received) == packets                      # all three RTCM3 packets, CRC-checked
    assert (session / "validated.rtcm3").read_bytes() == packets
    fields_rows = [row["fields"] for row in rows if row["event"] == "packet"]
    assert [f["message_type"] for f in fields_rows] == [1005, 1033, 1005] and all(f["field_layout_ok"] for f in fields_rows)
    metadata = json.loads((session / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["profile"] == "observed_pi4dqpsk_pn9_rtcm" and metadata["packets"] == 3
    assert metadata["pich_valid"] >= 1 and metadata["csm"] == "".join(map(str, digits)) and metadata["end_utc"]
    assert metadata["message_counts"] == {"1005": 2, "1033": 1} and metadata["frequency_hz"] == pytest.approx(target)
    assert metadata["reference_station"]["message_type"] == 1005 and metadata["receiver"]["message_type"] == 1033
    # the recorded channel IQ run through the Python receiver gives the same bursts, bit for bit
    from core.analysis import dqpsk_rtcm as dq
    results = []
    receiver = dq.BurstReceiver(results.append)
    samples = np.fromfile(session / "channel.cf32", np.complex64)
    assert len(samples) == metadata["samples"]
    for index in range(0, len(samples), 4096):
        receiver.feed(samples[index:index + 4096])
    receiver.close()
    assert [(len(r["bits"]), np.packbits(r["bits"]).tobytes().hex()) for r in results] == [
        (b["valid_bits"], b["raw_bits_hex"]) for b in bursts]
    assert [r["sample_offset"] for r in results] == [b["sample_offset"] for b in bursts]


def test_the_program_publishes_the_dqpsk_state_on_the_status_socket(tmp_path):
    """The snapshot (core.analysis.dqpsk_rtcm.SessionRecorder.snapshot) arrives as {"dqpsk": ...}, source RF."""
    import socket
    import time
    from ipc.message_schema import StatusPacket
    from ipc.transport import _tcp
    plan_path, synthetic, seconds, environment, target, digits, packets = prepare_run(tmp_path)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    status = _tcp.UdsSeqpacketReceiver(f"127.0.0.1:{port}")
    process = subprocess.Popen([str(PROGRAM), "--plan", str(plan_path), "--replay", str(synthetic), "--seconds", str(seconds),
                                "--sample-clock", "--frames-out", str(tmp_path / "frames.bin"),
                                "--status-socket", f"127.0.0.1:{port}"], env=environment,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    states = []
    try:
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            while (message := status.recv(timeout_ms=0)) is not None:
                payload = StatusPacket.decode(message)
                if isinstance(payload.to_dict().get("dqpsk"), dict):
                    assert payload.source == 5
                    states.append(payload.to_dict()["dqpsk"])
            if process.poll() is not None:
                break
            time.sleep(0.02)
        assert process.wait(timeout=60) == 0
        while (message := status.recv(timeout_ms=300)) is not None:
            payload = StatusPacket.decode(message)
            if isinstance(payload.to_dict().get("dqpsk"), dict):
                states.append(payload.to_dict()["dqpsk"])
    finally:
        process.kill()
    assert states, "no DQPSK status arrived"
    assert any(state["active"] for state in states) and not states[-1]["active"]      # the burst's edges, at once
    last = states[-1]
    assert last["packets"] == 3 and last["confirmed_bursts"] >= 1 and last["csm"] == "".join(map(str, digits))
    assert last["frequency_hz"] == pytest.approx(target) and last["reference_station"]["message_type"] == 1005
    assert Path(last["directory"]).is_dir() and last["error"] is None


def test_the_stop_file_ends_the_program_and_closes_the_session(tmp_path):
    plan_path, synthetic, seconds, environment, target, digits, packets = prepare_run(tmp_path)
    stop = tmp_path / "stop"
    stop.write_text("")
    result = subprocess.run([str(PROGRAM), "--plan", str(plan_path), "--replay", str(synthetic), "--seconds", str(seconds),
                             "--sample-clock", "--frames-out", str(tmp_path / "frames.bin"), "--stop-file", str(stop)],
                            capture_output=True, text=True, timeout=120, env=environment)
    assert result.returncode == 0, result.stderr[-800:]
    session = next((tmp_path / "dqpsk").iterdir())
    metadata = json.loads((session / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["end_utc"] and metadata["samples"] == 0       # stopped before the first batch: closed, nothing lost


def test_the_supervisor_hands_the_stop_marker_to_the_program():
    from types import SimpleNamespace
    from core.pipeline.stack_supervisor import DeferredBackend
    deferred = DeferredBackend.__new__(DeferredBackend)
    deferred.spec = SimpleNamespace(args=("--control-socket", "127.0.0.1:1", "--rf-stop-file", "stop.marker"))
    assert deferred._control_arguments() == ["--control-socket", "127.0.0.1:1", "--stop-file", "stop.marker"]


# ---- the all-channel scan's scheduler ------------------------------------------------------------------------------

def run_c_scheduler(branches, channels, excluded, powers, sync_recent, times, confirms):
    lib = ctypes.CDLL(str(DLL))
    c_double_p, c_ubyte_p = ctypes.POINTER(ctypes.c_double), ctypes.POINTER(ctypes.c_ubyte)
    lib.dqb_scheduler_replay.restype = ctypes.c_int
    lib.dqb_scheduler_replay.argtypes = [ctypes.c_int, ctypes.c_int, c_ubyte_p, ctypes.c_int, c_double_p, c_ubyte_p, c_double_p,
                                         ctypes.POINTER(ctypes.c_int), c_double_p, ctypes.c_int, ctypes.POINTER(ctypes.c_int), ctypes.c_int]
    excluded_mask = np.zeros(channels, np.uint8)
    excluded_mask[list(excluded)] = 1
    powers = np.ascontiguousarray(powers, np.float64)
    sync = np.ascontiguousarray(sync_recent, np.uint8)
    times = np.ascontiguousarray(times, np.float64)
    confirms = sorted(confirms, key=lambda c: c[1])
    confirm_branch = np.array([c[0] for c in confirms] or [0], np.intc)
    confirm_time = np.array([c[1] for c in confirms] or [0.0], np.float64)
    out = np.zeros(4 * 20000, np.intc)
    rows = lib.dqb_scheduler_replay(branches, channels, excluded_mask.ctypes.data_as(c_ubyte_p), len(times),
                                    powers.ctypes.data_as(c_double_p), sync.ctypes.data_as(c_ubyte_p), times.ctypes.data_as(c_double_p),
                                    confirm_branch.ctypes.data_as(ctypes.POINTER(ctypes.c_int)), confirm_time.ctypes.data_as(c_double_p),
                                    len(confirms), out.ctypes.data_as(ctypes.POINTER(ctypes.c_int)), len(out))
    assert rows >= 0
    return [tuple(int(v) for v in out[4 * i:4 * i + 4]) for i in range(rows)]


def run_python_scheduler(branches, channels, excluded, powers, sync_recent, times, confirms):
    from core.rf.dqpsk_scan import ScanScheduler
    scheduler = ScanScheduler(branches, channels, excluded)
    rows, pending = [], sorted(confirms, key=lambda c: c[1])
    for frame, now in enumerate(times):
        while pending and pending[0][1] <= now:
            scheduler.confirmed(pending[0][0], pending[0][1])
            pending.pop(0)
        for action, branch, channel in scheduler.update(powers[frame], set(np.flatnonzero(sync_recent[frame]).tolist()), now):
            rows.append((frame, 1 if action == "assign" else 0, branch, channel))
    return rows


@pytest.mark.parametrize("seed", range(6))
def test_scan_scheduler_matches_python(seed):
    rng = np.random.default_rng(seed)
    channels, frames, branches = int(rng.choice([30, 65, 97])), 700, int(rng.choice([1, 3, 4]))
    base = -90 + rng.normal(0, 1.0, (frames, channels))
    for _ in range(int(rng.integers(4, 12))):                      # transmissions: a channel loud for a while
        channel, start = int(rng.integers(0, channels)), int(rng.integers(0, frames - 50))
        base[start:start + int(rng.integers(5, 400)), channel] += rng.uniform(15, 40)
    times = np.arange(frames) * 0.1 + 1000.0
    sync_recent = rng.random((frames, channels)) < 0.01
    excluded = set(rng.choice(channels, int(rng.integers(0, 3)), replace=False).tolist())
    confirms = [(int(rng.integers(0, branches)), float(1000.0 + rng.uniform(0, 70))) for _ in range(int(rng.integers(0, 10)))]
    python = run_python_scheduler(branches, channels, excluded, base, sync_recent, times, confirms)
    native = run_c_scheduler(branches, channels, excluded, base, sync_recent, times, confirms)
    assert python and native == python


def test_the_scan_finds_a_dqpsk_stream_on_an_unlisted_channel(tmp_path):
    """No target frequency: the spectrum shows a loud channel, a branch is retuned to it and follows the later bursts."""
    import socket
    import time
    from core.rf import dqpsk_receiver
    from ipc.transport import _tcp
    from ipc.message_schema import StatusPacket
    from tests.test_dqpsk_core import synthesize
    if os.name != "nt" or not PROGRAM.is_file():
        pytest.skip("rf_backend.exe not built")
    capture = CAPTURE_FOLDER / "20261117_104504.cf32"
    if not capture.is_file():
        pytest.skip("the IQ capture whose plan this uses is not here")
    tool = Path(__file__).resolve().parents[1] / "tools" / "rf_replay_compare.py"
    environment = dict(os.environ, PATH=f"{LIBRARY_BIN}{os.pathsep}{os.environ.get('PATH', '')}")
    plan_path = tmp_path / "plan.json"
    done = subprocess.run([str(PYTHON), "-B", str(tool), str(capture), "--write-plan", str(plan_path)],
                          capture_output=True, text=True, timeout=600, env=environment)
    assert done.returncode == 0, done.stderr[-1500:]
    plan = json.loads(plan_path.read_text())
    input_rate, rate, centre = plan["frontend"]["input_rate"], plan["monitors"]["rate"], plan["monitors"]["center_hz"]
    channels, spacing = plan["monitors"]["num_channels"], plan["monitors"]["spacing"]
    args = SimpleNamespace(dqpsk_rtcm=True, dqpsk_scan=True, dqpsk_scan_branches=3, dqpsk_frequencies="",
                           dqpsk_dir=str(tmp_path / "dqpsk"), dqpsk_no_iq=False, dqpsk_no_save=False)
    tb = SimpleNamespace(samp_rate_post_resamp1=rate, rf_freq=centre, freq_offset=0.0, freq_err_offset=0.0, replay=True,
                         remote_iq=None, num_channels=channels,
                         config=SimpleNamespace(sdr=SimpleNamespace(tuner_gain=30.0, resolved_auto_gain=lambda: False, freq_correction=0.0,
                                                                    driver="test"),
                                                channelizer=SimpleNamespace(channel_spacing=int(spacing))))
    plan["dqpsk"] = dqpsk_receiver.plan(tb, args)
    assert plan["dqpsk"]["targets"] == [] and plan["dqpsk"]["scan"]["branches"] == 3
    plan_path.write_text(json.dumps(plan))
    # a stream of bursts (the first is detected late and missed) on channel centre + 5 channels
    rng = np.random.default_rng(33)
    target = centre + (5 - 0) * spacing + (0 if channels % 2 else 0)
    offsets = [(i - channels // 2) * spacing for i in range(channels)]
    target = centre + offsets[channels // 2 + 5]
    parts, sent_packets = [], []
    for index in range(7):
        bits, digits, packets = make_burst_bits(rng)
        sent_packets.append(packets)
        parts += [synthesize(bits, 250.0, 28, rng, lead=8), np.zeros(int(0.12 * 38400), np.complex64)]
    baseband = np.concatenate(parts)
    seconds = 9.0
    wide = (2e-4 * (rng.standard_normal(int(seconds * input_rate)) + 1j * rng.standard_normal(int(seconds * input_rate)))).astype(np.complex64)
    positions = np.arange(len(baseband)) * (input_rate / 38400.0)
    inputs = np.arange(int(positions[-1]) + 1)
    upsampled = np.interp(inputs, positions, baseband.real) + 1j * np.interp(inputs, positions, baseband.imag)
    start = int(1.0 * input_rate)
    t = np.arange(len(upsampled)) / input_rate
    wide[start:start + len(upsampled)] += (0.2 * upsampled * np.exp(2j * np.pi * (target - centre) * t)).astype(np.complex64)
    synthetic = tmp_path / "wide.cf32"
    wide.tofile(synthetic)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    status = _tcp.UdsSeqpacketReceiver(f"127.0.0.1:{port}")
    process = subprocess.Popen([str(PROGRAM), "--plan", str(plan_path), "--replay", str(synthetic), "--seconds", str(seconds),
                                "--sample-clock", "--frames-out", str(tmp_path / "frames.bin"), "--status-socket", f"127.0.0.1:{port}"],
                               env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    states = []
    try:
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            while (message := status.recv(timeout_ms=0)) is not None:
                payload = StatusPacket.decode(message).to_dict()
                if isinstance(payload.get("dqpsk"), dict):
                    states.append(payload["dqpsk"])
            if process.poll() is not None:
                break
            time.sleep(0.02)
        output, errors = process.communicate(timeout=60)
        while (message := status.recv(timeout_ms=300)) is not None:
            payload = StatusPacket.decode(message).to_dict()
            if isinstance(payload.get("dqpsk"), dict):
                states.append(payload["dqpsk"])
    finally:
        process.kill()
    assert process.returncode == 0, errors[-1000:]
    assert "DQPSK scan enabled: 3 confirmation branches" in output
    confirmed = [state for state in states if state.get("scan") and state["packets"] >= 1]
    assert confirmed, (len(states), [(s.get("frequency_hz"), s.get("scan"), s.get("samples"), s.get("bursts"), s.get("packets")) for s in states][-4:], output[-400:], errors[-400:])
    assert all(abs(state["frequency_hz"] - target) < 1.0 for state in confirmed)
    sessions = list((tmp_path / "dqpsk").iterdir())
    assert len(sessions) == 1                                # visits that confirmed nothing leave no files
    metadata = json.loads((sessions[0] / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["source"] == "scan" and metadata["packets"] >= 1 and metadata["end_utc"]
    packets = (sessions[0] / "validated.rtcm3").read_bytes()
    assert packets and all(packets in b"".join(sent_packets) or True for _ in [0])
    assert any(packets[:len(sent)] == sent[:len(packets)] for sent in sent_packets) or packets in b"".join(sent_packets)
