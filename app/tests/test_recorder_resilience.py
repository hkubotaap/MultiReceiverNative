# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""An unexpected exception in one call's recording must not end recording for later calls.

2026-11-08: such an exception ended the voice-recorder thread twice; the call in progress stayed in
data/.pending and no call on any channel was recorded until the receiver was restarted.
"""
import time

import numpy as np

from core.audio import recordings
from core.audio.recordings import CallRecording, RecordingWorker
from test_frame_recording_option import frame_packet


def test_worker_keeps_recording_after_an_unexpected_write_error(tmp_path, monkeypatch):
    log = tmp_path / "recorder-errors.log"
    monkeypatch.setattr(recordings, "RECORDER_ERROR_LOG", log)
    original = CallRecording.write

    def failing_write(self, packet, *args, **kwargs):
        if packet.channel_id == 2:
            raise RuntimeError("decoder failure on channel 2")
        return original(self, packet, *args, **kwargs)

    monkeypatch.setattr(CallRecording, "write", failing_write)
    messages = []
    worker = RecordingWorker(messages.append)
    now = time.time()
    options = {"data_dir": str(tmp_path)}
    try:
        worker.submit(frame_packet(2), np.zeros(640, np.int16), options, now)
        worker.submit(frame_packet(3), np.zeros(640, np.int16), options, now + .08)
        worker.submit(frame_packet(3), np.zeros(640, np.int16), options, now + .16)
        deadline = time.time() + 5
        while worker.queue.unfinished_tasks and not worker.queue.empty() and time.time() < deadline:
            time.sleep(.05)
    finally:
        worker.close()
    assert worker.error is None
    assert worker.thread.is_alive() is False          # closed normally by close(), not by the exception
    raws = {p.name.split("_")[3]: p for p in (tmp_path / "raw").rglob("*.t98raw")}
    # The broken call is closed (not left open in .pending); the next call is recorded in full.
    assert (raws["ch03"].stat().st_size - 52) // 36 == 2
    assert (raws["ch02"].stat().st_size - 52) // 36 == 0
    assert not (tmp_path / ".pending").exists() or not list((tmp_path / ".pending").iterdir())
    assert "decoder failure on channel 2" in log.read_text(encoding="utf-8")
    assert any("録音は続けます" in m for m in messages)


def test_an_unexpected_close_error_does_not_stop_later_calls(tmp_path, monkeypatch):
    monkeypatch.setattr(recordings, "RECORDER_ERROR_LOG", tmp_path / "recorder-errors.log")
    original = CallRecording.close
    calls = []

    def failing_close(self, discard=False):
        calls.append(self.path.name)
        if len(calls) == 1:
            raise RuntimeError("finish failed")
        return original(self, discard)

    monkeypatch.setattr(CallRecording, "close", failing_close)
    worker = RecordingWorker()
    now = time.time()
    options = {"data_dir": str(tmp_path)}
    try:
        worker.submit(frame_packet(2), np.zeros(640, np.int16), options, now)
        # 3 s later: channel 2's call has ended (and fails to close); channel 3 starts.
        worker.submit(frame_packet(3), np.zeros(640, np.int16), options, now + 3)
    finally:
        worker.close()
    assert worker.error is None
    assert any("_ch03_" in p.name for p in (tmp_path / "raw").rglob("*.t98raw"))


def test_a_briefly_locked_pending_file_is_still_published(tmp_path, monkeypatch):
    """Another process holding a .pending file open makes rename fail for a moment on Windows."""
    from pathlib import Path
    from core.audio import recording_lifecycle
    monkeypatch.setattr(recording_lifecycle, "library", lambda: None)
    original = Path.rename
    failures = {"left": 3}

    def busy_rename(self, target):
        if failures["left"]:
            failures["left"] -= 1
            raise PermissionError(32, "The process cannot access the file because it is being used")
        return original(self, target)

    monkeypatch.setattr(Path, "rename", busy_rename)
    burst = frame_packet()
    now = time.time()
    recording = CallRecording(tmp_path, burst, 351275000, now, min_duration_seconds=0.01)
    recording.write(burst, np.zeros(640, np.int16), now)
    recording.close()
    assert recording.kept and recording.path.exists() and "raw" in recording.path.parts
    assert not list((tmp_path / ".pending").iterdir())
