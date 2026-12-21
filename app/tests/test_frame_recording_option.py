# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The receiver option controls persistence at each call's boundary."""
import json
import time
import wave
from dataclasses import replace

import numpy as np
import pytest

from core.audio.recordings import AudioSettings, CallRecording, RecordingWorker
from test_voice_playback import packet


def frame_packet(channel=2):
    return replace(packet(frame_rx_hex="0123456789abcdef" * 6,
                          frame_dw_hex="fedcba9876543210" * 6), channel_id=channel)


def read_frames(root):
    return [json.loads(line) for path in (root / "edu").rglob("*.jsonl")
            for line in path.read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize("enabled", [False, True])
def test_call_option_adds_frame_bits_without_changing_raw_or_wav(tmp_path, enabled):
    from post_decode import read_raw
    now = time.time()
    burst = frame_packet()
    recording = CallRecording(tmp_path, burst, 351275000, now, record_frame_bits=enabled)
    pcm = np.arange(640, dtype=np.int16)
    recording.write(burst, pcm, now)
    recording.close()
    frame = read_frames(tmp_path)[0]
    for key in ("frame_rx_hex", "frame_dw_hex"):
        assert (key in frame) is enabled
        if enabled:
            assert frame[key] == burst.quality[key]
    assert frame["seq"] == burst.sequence and frame["sacch"]["crcOK"] is True
    assert b"".join(read_raw(recording.path)[1][0]) == burst.payload
    with wave.open(str(recording.wav_path), "rb") as stream:
        assert stream.getnframes() == 640 and stream.getframerate() == 8000
        assert stream.readframes(640) == pcm.astype("<i2").tobytes()


def test_worker_applies_a_changed_option_to_the_next_call(tmp_path):
    worker = RecordingWorker()
    now = time.time()
    options = {"data_dir": str(tmp_path), "record_frame_bits": False}
    try:
        worker.submit(frame_packet(), np.zeros(640, np.int16), options, now)
        options["record_frame_bits"] = True
        worker.submit(frame_packet(), np.zeros(640, np.int16), options, now + .08)
        worker.submit(frame_packet(3), np.zeros(640, np.int16), options, now + .16)
    finally:
        worker.close()
    assert worker.error is None
    files = list((tmp_path / "edu").rglob("*.jsonl"))
    assert len(files) == 2
    for path in files:
        frames = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        enabled = "_ch03_" in path.name
        assert len(frames) == (1 if enabled else 2)
        assert all(("frame_rx_hex" in frame) is enabled for frame in frames)
        assert all(("frame_dw_hex" in frame) is enabled for frame in frames)


def test_legacy_settings_do_not_enable_frame_bits_and_reload_is_boolean(tmp_path):
    path = tmp_path / "audio_settings.json"
    path.write_text(json.dumps({"recording": True}), encoding="utf-8")
    settings = AudioSettings(path, tmp_path)
    assert settings.poll(0)["record_frame_bits"] is False
    for now, value, expected in ((1, True, True), (2, "false", True), (3, False, False),
                                 (4, 1, False), (5, None, False)):
        path.write_text(json.dumps({"record_frame_bits": value}), encoding="utf-8")
        assert settings.poll(now)["record_frame_bits"] is expected


def test_turning_off_recording_still_disables_frame_storage(tmp_path):
    worker = RecordingWorker()
    try:
        worker.submit(frame_packet(), np.zeros(640, np.int16),
                      {"data_dir": str(tmp_path), "record_frame_bits": True, "recording": False}, time.time())
    finally:
        worker.close()
    assert worker.error is None
    assert read_frames(tmp_path) == []
