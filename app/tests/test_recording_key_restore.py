# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""A delayed secret key must restore the saved call, including its head."""
from dataclasses import replace
import json
from pathlib import Path
import threading
import time
import wave

import numpy as np
import pytest

from core.audio.recording_repair import repair_key_waiting_wav
from core.audio.recordings import RecordingWorker
from core.audio.voice_playback import INITIAL_SPEECH_AGC_GAIN, VoicePlayback
from core.crypto.pn_sequence import generate_pn_sequence_196
from core.crypto.secret_key import pack_secret_key
from core.crypto.secret_voice import descramble_burst
from ipc.message_schema import VoiceBurstPacket
from vendor.ambe2 import bitio


def secret_packet(key, channel=2, index=0, csm="201234567"):
    clear = bitio.info49_to_t49(bytes(7))
    cipher = descramble_burst([clear] * 4, generate_pn_sequence_196(key))
    payload = b"".join(bitio.c_to_dibit36(bitio.encode_u(bitio.info49_to_u(
        bitio.t49_to_info49(block)))) for block in cipher)
    return VoiceBurstPacket(index, channel, 1, 0, index, 1, payload,
                            {"crc_ok": True, "parity_ok": True, "mode": 3, "csm": csm,
                             "sacch": {"UserCode": 137, "MakerCode": 0, "CallStat": 1}, "missed": 0})


def options(root, **changes):
    return {"data_dir": str(root), "speaker_agc": False, "noise_suppression": False,
            "frequencies": {"2": 351212500, "3": 351218750}, **changes}


def pcm_file(path):
    with wave.open(str(path), "rb") as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")


def send_waiting(worker, root, key, count=12, session=7, known_after=None, started=None, **settings):
    now = time.time() if started is None else started
    config = options(root, **settings)
    for index in range(count):
        known = known_after is not None and index >= known_after
        worker.submit(secret_packet(key, index=index), np.full(640, 100 if known else 0, np.int16),
                      config, now + index * .08, session_id=session, key=key if known else 0,
                      playback={"actions": ["VOICE" if known else "FORCED_MUTE"] * 4,
                                "reason": "Playing" if known else "Key required"})


@pytest.mark.parametrize("series", [0, 1, 10, 15])
@pytest.mark.parametrize("known_after", [None, 10])
def test_key_restores_wav_from_start_even_without_a_followup_burst(tmp_path, series, known_after):
    key = pack_secret_key(series, 12345)
    errors = []
    worker = RecordingWorker(errors.append)
    send_waiting(worker, tmp_path, key, known_after=known_after)
    # The result can arrive after the last packet; no future burst is needed.
    worker.note_key(2, 7, key)
    worker.close()
    assert worker.error is None and errors == [] and worker.repairs.completed == 1
    raw = next((tmp_path / "raw").rglob("*.t98raw"))
    assert raw.read_bytes()[52:] == b"".join(secret_packet(key, index=i).payload for i in range(12))
    wav = next((tmp_path / "rec").rglob("*.wav"))
    actual = pcm_file(wav)
    decoder = VoicePlayback(agc_gain=INITIAL_SPEECH_AGC_GAIN)
    expected = np.concatenate([decoder.decode(secret_packet(key, index=i), key, options(tmp_path))[0]
                               for i in range(12)])
    assert len(actual) == 7680 and np.any(actual[:6400])
    np.testing.assert_array_equal(actual, expected)
    rows = [json.loads(line) for line in next((tmp_path / "edu").rglob("*.jsonl")).read_text(encoding="utf-8").splitlines()]
    assert rows[0]["capture_playback"]["reason"] == "Key required"
    assert all(row["playback"]["key_restored"] for row in rows)
    assert all(row["playback"]["reason"] == "Playing" for row in rows)
    assert not list(tmp_path.rglob("*.tmp"))


def test_late_result_restores_only_the_matching_closed_session(tmp_path):
    errors = []
    worker = RecordingWorker(errors.append)
    key = pack_secret_key(10, 12345)
    started = time.time()
    send_waiting(worker, tmp_path, key, count=4, session=7, started=started)
    # Same station/frequency, but a new secret session must have its own file/key.
    send_waiting(worker, tmp_path, pack_secret_key(1, 99), count=4, session=9, started=started + .4)
    worker.note_key(2, 7, key)
    worker.close()
    assert worker.error is None and errors == [] and worker.repairs.completed == 1
    files = sorted((tmp_path / "rec").rglob("*.wav"))
    assert len(files) == 2 and np.any(pcm_file(files[0])) and not np.any(pcm_file(files[1]))


def test_no_key_and_discarded_calls_never_publish_fake_restoration(tmp_path):
    worker = RecordingWorker()
    send_waiting(worker, tmp_path, 12345, count=4)
    worker.close()
    assert not np.any(pcm_file(next((tmp_path / "rec").rglob("*.wav"))))
    assert worker.repairs.completed == 0
    dropped = tmp_path / "short"
    worker = RecordingWorker()
    send_waiting(worker, dropped, 12345, count=4, known_after=3, min_recording_seconds=1)
    worker.close()
    assert not list((dropped / "rec").rglob("*.wav")) and worker.repairs.completed == 0


def test_plaintext_recording_is_not_replaced_by_a_secret_notice(tmp_path):
    worker = RecordingWorker()
    packet = replace(secret_packet(12345), call_stat=0)
    worker.submit(packet, np.full(640, 321, np.int16), options(tmp_path), time.time(), session_id=7,
                  playback={"actions": ["VOICE"] * 4, "reason": "Playing"})
    worker.note_key(2, 7, 12345)
    worker.close()
    assert worker.repairs.completed == 0
    assert np.all(pcm_file(next((tmp_path / "rec").rglob("*.wav"))) == 321)


def test_initial_unknown_control_keeps_the_same_recording_when_secret_session_starts(tmp_path):
    worker = RecordingWorker()
    key = 12345
    started = time.time()
    first = secret_packet(key)
    first = replace(first, call_stat=0, quality={**first.quality, "crc_ok": False})
    worker.submit(first, np.zeros(640, np.int16), options(tmp_path), started, session_id=6,
                  playback={"actions": ["FORCED_MUTE"] * 4, "reason": "Call state pending"})
    send_waiting(worker, tmp_path, key, count=4, session=7, started=started + .08)
    worker.note_key(2, 7, key)
    worker.close()
    files = list((tmp_path / "rec").rglob("*.wav"))
    assert len(files) == 1 and len(pcm_file(files[0])) == 3200
    assert np.any(pcm_file(files[0])[:640]) and worker.repairs.completed == 1


def test_failed_metadata_publish_rolls_back_the_original_wav(tmp_path, monkeypatch):
    # This test injects failure through os.replace on the legacy adapter.
    # Native publication has separate tests using actual Windows share locks.
    from core.audio import repair_publish
    monkeypatch.setattr(repair_publish,'library',lambda:None)
    worker = RecordingWorker()
    send_waiting(worker, tmp_path, 12345, count=4)
    worker.close()
    raw = next((tmp_path / "raw").rglob("*.t98raw"))
    edu = next((tmp_path / "edu").rglob("*.jsonl"))
    wav = next((tmp_path / "rec").rglob("*.wav"))
    originals = [path.read_bytes() for path in (raw, edu, wav)]
    from core.audio import recording_repair as module
    replace_file = module.os.replace

    def blocked(source, destination):
        if Path(destination) == edu:
            raise PermissionError("EDU locked")
        return replace_file(source, destination)

    monkeypatch.setattr(module.os, "replace", blocked)
    with pytest.raises(PermissionError, match="EDU locked"):
        repair_key_waiting_wav(raw, edu, wav, 12345, options(tmp_path))
    assert [path.read_bytes() for path in (raw, edu, wav)] == originals
    assert not list(tmp_path.rglob("*.tmp"))


def test_restoration_does_not_block_the_recording_queue(tmp_path):
    entered, release = threading.Event(), threading.Event()
    errors = []

    def slow_repair(*args):
        assert threading.current_thread().name == "recording-key-restore"
        entered.set()
        assert release.wait(3)
        return True

    worker = RecordingWorker(errors.append, repair_function=slow_repair)
    started = time.time()
    send_waiting(worker, tmp_path, 12345, count=4, started=started, known_after=3)
    # A different station closes the first call and starts background synthesis.
    packet = secret_packet(99, csm="209999999")
    worker.submit(packet, np.zeros(640, np.int16), options(tmp_path), started + .4, session_id=9)
    try:
        assert entered.wait(2)
        worker.submit(replace(packet, channel_id=3), np.zeros(640, np.int16), options(tmp_path),
                      started + .5, session_id=11)
        deadline = time.monotonic() + 2
        while 3 not in worker.sessions and time.monotonic() < deadline:
            time.sleep(.01)
        assert 3 in worker.sessions and worker.error is None
    finally:
        release.set()
        worker.close()
    assert errors == []


def test_repair_error_is_reported_without_stopping_recording(tmp_path):
    errors = []

    def broken(*args):
        raise RuntimeError("decoder failure")

    worker = RecordingWorker(errors.append, repair_function=broken)
    send_waiting(worker, tmp_path, 12345, known_after=10)
    worker.close()
    assert worker.error is None and len(errors) == 1 and "decoder failure" in errors[0]
    assert not np.any(pcm_file(next((tmp_path / "rec").rglob("*.wav")))[:6400])


def test_restoration_metadata_updates_quality_without_losing_capture_evidence(tmp_path):
    from core.analysis.recording_quality import load_rows, analyze_frames
    from post_decode import read_raw
    worker = RecordingWorker()
    send_waiting(worker, tmp_path, 12345, known_after=10)
    worker.close()
    raw = next((tmp_path / "raw").rglob("*.t98raw"))
    edu = next((tmp_path / "edu").rglob("*.jsonl"))
    rows, bad = load_rows(edu)
    result = analyze_frames(read_raw(raw)[1], rows, bad)
    assert result["wav_key_restored"] and result["loss_pct"] == 0
    assert result["counts"]["forced_mute"] == 0
    assert sum(r["capture_playback"]["reason"] == "Key required" for r in rows) == 10
