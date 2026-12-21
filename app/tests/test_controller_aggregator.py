# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's C++ aggregator (controller_replay.exe) against core.pipeline.stack_supervisor.StatusAggregator, on a
synthetic stream covering every packet kind and on a real recording of the controller's traffic."""
import json
from pathlib import Path
import random
import struct
import subprocess
import sys

import pytest

from core.pipeline import stream_recorder as recorder
from ipc.message_schema import (STATUS_SOURCE_AUDIO, STATUS_SOURCE_PROTOCOL, STATUS_SOURCE_RF, STATUS_SOURCE_SECRET,
                                StatusPacket)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import replay_aggregator  # noqa: E402

NATIVE = Path(__file__).resolve().parents[2] / "native_ui"
CANDIDATES = [NATIVE / "bin" / "controller_replay.exe", NATIVE / "build" / "controller_replay.exe"]
EXE = next((path for path in CANDIDATES if path.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="controller_replay.exe is not built")


def native_replay(path, every=0):
    result = subprocess.run([str(EXE), str(path), "--every", str(every)], capture_output=True, check=True)
    return json.loads(result.stdout.decode("utf-8"))


def write(path, packets):
    with open(path, "wb") as handle:
        handle.write(recorder.MAGIC)
        for index, data in enumerate(packets):
            handle.write(struct.pack("<dBI", index * 0.05, recorder.SERVICE_STATUS, len(data)) + data)
            if index % 7 == 0:   # other kinds are skipped by both
                handle.write(struct.pack("<dBI", index * 0.05, recorder.UI_REQUEST, 2) + b"{}")


def packet(source, channel, payload, sequence=0):
    return StatusPacket.from_dict(sequence, 1000 + sequence, source, channel, payload).encode()


def quality(session="s1", updated=10.0, started=1.0, **override):
    value = dict(session=session, received=10, lost=1, loss_unknown=0, voice=20, fec_bad=2, unknown=0, fec_unknown=0,
                 max_gap_ms=80, started=started, updated=updated, csm="A1")
    value.update(override)
    return value


def synthetic_packets():
    rng = random.Random(5)
    out = []
    P, A, S, R = STATUS_SOURCE_PROTOCOL, STATUS_SOURCE_AUDIO, STATUS_SOURCE_SECRET, STATUS_SOURCE_RF
    for channel in (1, 2, 3):
        out += [packet(P, channel, dict(event="channel_state", rx_status="OPEN", protocol_status="Voice", csm="A1",
                                        sacch=dict(UserCode=98, CallStat=1), protocol_debug="x")),
                packet(A, channel, dict(event="channel_state", audio_status="Playing", crc_percent=87.5, secret_key=0,
                                        secret_status="Idle", playback_active=1, audio_debug="d",
                                        reception_quality=quality(updated=10 + channel))),
                packet(A, channel, dict(event="channel_state", crc_percent=150, reception_quality=quality(updated=5.0))),   # older: kept out
                packet(A, channel, dict(event="channel_state", crc_percent=None, reception_quality=quality(fec_bad=99))),   # invalid
                packet(A, channel, dict(event="channel_state", reception_quality=quality(received=10.0))),                  # float count
                packet(A, channel, dict(event="channel_state", playback_active=0, crc_percent="42.5")),
                packet(S, channel, dict(event="channel_state", secret_status="Key found", secret_key=1234, secret_cache_keys=[1, 2])),
                packet(R, channel, dict(event="channel_state", rf_debug="lvl 3")),
                packet(P, channel, dict(event="channel_state", rx_status="CLOSE", sacch=None))]
    out += [packet(P, 0, dict(event="other")), packet(A, 9, dict(event="service_metrics", summary="audio busy")),
            packet(A, 0, dict(event="service_metrics", summary="audio busy")), packet(R, 0, dict(event="service_metrics", summary=3)),
            packet(STATUS_SOURCE_AUDIO, 0, dict(timing=dict(blocks=dict(a=1)))), packet(P, 0, dict(timing=dict(x=2))),
            packet(R, 0, dict(spectrum=dict(seq=1, bins=[1, 2, 3]))), packet(A, 0, dict(spectrum=dict(seq=9))),
            packet(R, 0, dict(unknown_signals={"5": 3.5, " 6 ": "7.25", "7.0": 1, "x": 2, "8": None, "9": True, "1_0": 4})),
            packet(R, 0, dict(rf_network=dict(clients=2))),
            packet(R, 0, dict(freq_error=dict(estimate_hz=1.5, applied_hz=0, suggested_hz=2, spread_hz=3.0, channels=4, samples=5))),
            packet(R, 0, dict(freq_error=dict(estimate_hz=1.5, applied_hz=0, suggested_hz=2, spread_hz=3.0, channels=4, samples=5))),
            packet(R, 0, dict(freq_error=dict(estimate_hz=True, applied_hz=0, suggested_hz=2, spread_hz=3.0, channels=4, samples=5))),
            packet(R, 4, dict(eye=dict(a=1))), packet(R, 4, dict(eye=dict(a=2))), packet(R, 7, dict(eye=dict(b=1))),
            packet(R, 0, dict(gain_state=dict(db=3))), packet(R, 0, dict(gain_state=dict(db=3))),
            packet(R, 0, dict(hackrf_gain=dict(lna_gain=16, vga_gain=20, amp=True, auto=False))),
            packet(R, 0, dict(hackrf_gain=dict(lna_gain=17, vga_gain=20, amp=True, auto=False))),
            packet(R, 0, dict(hackrf_gain=dict(lna_gain=16, vga_gain=20, amp=1, auto=False))),
            packet(R, 3, dict(dqpsk=dict(frequency_hz=351200000, confirmed_bursts=1))),
            packet(R, 3, dict(dqpsk=dict(frequency_hz=351200000.0, confirmed_bursts=2))),
            packet(R, 3, dict(dqpsk=dict(frequency_hz=351300000.5))), packet(R, 3, dict(dqpsk=dict(frequency_hz=-1))),
            packet(R, 0, dict(iq_capture=dict(state="recording", seconds=2))),
            b"\x00" * 5, b"not a packet at all, but long enough to hold a header........",
            struct.pack("<HHIQHHI", 1, 3, 0, 0, 5, 0, 99) + b"{}",   # a length that does not match
            struct.pack("<HHIQHHI", 1, 3, 0, 0, 5, 0, 7) + b"[1,2,3]",  # a JSON array, not an object
            struct.pack("<HHIQHHI", 1, 3, 0, 0, 5, 0, 3) + b"{x}"]
    rng.shuffle(out)
    return out


def same(path, every):
    got, want = native_replay(path, every), replay_aggregator.replay(path, every)
    assert got["packets"] == want["packets"] and got["bad"] == want["bad"]
    assert got["changed"] == want["changed"]
    assert got["checkpoints"] == want["checkpoints"]
    assert got["final"] == want["final"]


def test_synthetic_stream_matches(tmp_path):
    for seed_shuffle in range(8):
        packets = synthetic_packets()
        random.Random(seed_shuffle).shuffle(packets)
        path = tmp_path / f"synthetic{seed_shuffle}.bin"
        write(path, packets)
        same(path, 5)


def test_decode_errors_and_odd_packets_do_not_change_state(tmp_path):
    path = tmp_path / "odd.bin"
    write(path, [b"", b"\x01", packet(STATUS_SOURCE_RF, 0, dict(freq_error=dict(estimate_hz="1")))])
    same(path, 1)


@pytest.mark.skipif(not list(Path(r"D:\ai\DCR_Receiver\diagnostics\stream").glob("session_*.bin")), reason="no recorded session here")
def test_real_recording_matches():
    path = sorted(Path(r"D:\ai\DCR_Receiver\diagnostics\stream").glob("session_*.bin"))[0]
    same(path, 400)


# --- the display frames (stage 1b) ----------------------------------------------------------------------------------
def spectrum_packet(count=64, seed=1):
    import base64
    import numpy as np
    bins = np.random.RandomState(seed).uniform(-120, -30, count).astype("<f2")
    return packet(STATUS_SOURCE_RF, 0, dict(spectrum=dict(seq=seed, bins=base64.b64encode(bins.tobytes()).decode(), center_hz=351.3e6, rate=8e5)))


def frame_packets():
    P, A, S = STATUS_SOURCE_PROTOCOL, STATUS_SOURCE_AUDIO, STATUS_SOURCE_SECRET
    modes = ["Data", "DQPSK", "UNKNOWN", "Playing", "Key required", "CRC muted", "Key mismatch", "Excluded", "Call state pending",
             "Replaying from start", "Idle", "something else"]
    out = [spectrum_packet()]
    for index, audio in enumerate(modes, start=1):
        sacch = [None, {}, dict(UserCode=98, MakerCode=7, CallStat=0), dict(UserCode=5, MakerCode=65535, CallStat=1),
                 dict(UserCode=1, CallStat=2)][index % 5]
        out += [packet(P, index, dict(event="channel_state", rx_status="OPEN" if index % 3 else "CLOSE",
                                      protocol_status="Sync Burst" if index % 4 == 0 else "Voice", csm="受信局" if index % 2 else None,
                                      sacch=sacch)),
                packet(A, index, dict(event="channel_state", audio_status=audio, crc_percent=[None, 0, 55.5, 100, 250, -5][index % 6],
                                      playback_active=index % 2 == 0, secret_key=[0, 1234, 3 * 32768 + 77, 32767][index % 4],
                                      secret_status="Idle")),
                packet(S, index, dict(event="channel_state", secret_status="Key found" if index % 2 else "Idle"))]
    out += [packet(P, 20, dict(event="channel_state", rx_status="OPEN", csm="x" * 20)),                      # a label too long: no frame
            packet(P, 21, dict(event="channel_state", rx_status="OPEN", csm="12345678901234"))]              # 14 bytes fits
    return out


def frame_spec(channel_count=16, **override):
    spec = dict(channels=[dict(slot=i, number=i, group="CH" if i % 2 else "468中継", frequency=351.0e6 + i * 6250) for i in range(1, channel_count + 1)],
                seconds=12.5, now=0.5, wall=1.7e9 + 3.25, verified=True)
    spec.update(override)
    return spec


def final_frames(tmp_path, packets, spec):
    path, spec_path = tmp_path / "frames.bin", tmp_path / "spec.json"
    write(path, packets)
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    result = subprocess.run([str(EXE), str(path), "--final-frame", str(spec_path)], capture_output=True, check=True)
    return json.loads(result.stdout.decode("utf-8"))["final_frame"], replay_aggregator.replay(path, 0, spec)["final_frame"]


def test_frame_bytes_match_for_every_display_state(tmp_path):
    packets = frame_packets()
    # the aggregator clock of a replay is the record index * 0.05 s: playback_updated_at is the time of the packet
    for verified in (True, False):
        for now in (0.0, 0.7, 1.4, 1.6, 3.0, 1000.0):
            got, want = final_frames(tmp_path, packets, frame_spec(now=now, verified=verified))
            assert got == want
            assert got is not None


def test_frame_corner_cases(tmp_path):
    packets = frame_packets()
    assert final_frames(tmp_path, [], frame_spec())[0] is None                                     # no spectrum, nothing to show
    got, want = final_frames(tmp_path, [], frame_spec(no_spectrum=[351.3e6, 8e5]))
    assert got == want and got is not None                                                          # a flat spectrum, no channels yet
    got, want = final_frames(tmp_path, packets, frame_spec(channel_count=24))                     # channel 20 holds a 20-byte CSM
    assert got == want and got is None
    got, want = final_frames(tmp_path, packets, frame_spec(channel_count=200))                    # more channels than a frame holds
    assert got == want and got is None
    got, want = final_frames(tmp_path, packets + [packet(STATUS_SOURCE_RF, 0, dict(spectrum=dict(bins="!!", center_hz=1, rate=1)))],
                             frame_spec())
    assert got == want                                                                              # a spectrum that cannot be read
    got, want = final_frames(tmp_path, packets + [spectrum_packet(count=15)], frame_spec())
    assert got == want and got is None                                                              # fewer than 16 bins
    got, want = final_frames(tmp_path, packets + [spectrum_packet(count=4096, seed=9)], frame_spec())
    assert got == want and got is not None
    got, want = final_frames(tmp_path, packets, frame_spec(seconds=-1.0))
    assert got == want and got is None
    got, want = final_frames(tmp_path, packets + [packet(STATUS_SOURCE_AUDIO, 3, dict(event="channel_state", secret_key=-5))], frame_spec())
    assert got == want and got is None                                                              # a secret key the Python rejects


@pytest.mark.skipif(not list(Path(r"D:\ai\DCR_Receiver\diagnostics\stream").glob("session_*.bin")), reason="no recorded session here")
def test_recorded_display_frames_are_rebuilt_byte_for_byte():
    from core.rf.channel_plan import call_stat_verified
    path = sorted(Path(r"D:\ai\DCR_Receiver\diagnostics\stream").glob("session_*.bin"))[0]
    first = next(data for _t, kind, data in recorder.read_records(path) if kind == recorder.UI_SNAPSHOT)
    frequency = struct.unpack_from("<d", first, 40 + 4 + 32)[0]
    result = subprocess.run([str(EXE), str(path), "--frames", "--call-stat-verified", str(int(call_stat_verified(frequency)))],
                            capture_output=True, check=True)
    report = json.loads(result.stdout.decode("utf-8"))["frame_report"]
    assert report["frames"] > 100 and report["mismatches"] == []
    assert report["matched"] == report["frames"]
