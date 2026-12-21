# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Finish a closed secret WAV after its call's key arrives, off the RF thread."""
import os
from pathlib import Path
import queue
import threading

from core.crypto.secret_key import valid_secret_key


def repair_key_waiting_wav(raw_path, edu_path, wav_path, key, options):
    """Re-decode a closed call atomically; keep original actions in capture_playback.

    RAW is immutable. Both replacement files are prepared and checked before
    publishing. If EDU replacement fails, roll the WAV back to its original.
    Lost slots retain the existing WAV's timing (one 640-sample piece per RAW
    burst), while the decoder still receives the original quality/loss data.
    """
    if not key or not valid_secret_key(key):
        raise ValueError("Invalid recording key")
    from core.audio import independent_ambe
    from core.audio.repair_packet import builder
    _packet = builder()

    if not independent_ambe.available():
        raise RuntimeError("AMBE+2 decoder unavailable")
    raw_path, edu_path, wav_path = map(Path, (raw_path, edu_path, wav_path))
    paths = (raw_path, edu_path, wav_path)
    from core.audio.repair_execution import run
    return run(paths, key, options, _packet)


class RecordingRepairWorker:
    """Serial native synthesis, independent from receiving and recording I/O."""
    def __init__(self, error_callback, repair_function=None):
        self.queue = queue.Queue(maxsize=128)
        self.error_callback = error_callback
        self.repair_function = repair_function or repair_key_waiting_wav
        self.thread = None
        self.completed = 0
        self.closed = False

    def submit(self, recording):
        if self.closed:
            return
        if self.thread is None:
            self.thread = threading.Thread(target=self._run, name="recording-key-restore", daemon=True)
            self.thread.start()
        job = (recording.path, recording.edu_path, recording.wav_path,
               recording.decryption_key, dict(recording.repair_options))
        try:
            self.queue.put_nowait(job)
        except queue.Full:
            self.error_callback("録音WAVの再復号待ちが満杯です。RAWと現在のWAVは保持しています。")

    def _run(self):
        while True:
            job = self.queue.get()
            if job is None:
                return
            try:
                self.completed += bool(self.repair_function(*job))
            except Exception as exc:
                self.error_callback(f"録音WAVの再復号に失敗しました ({Path(job[0]).name}): {exc}")

    def close(self):
        self.closed = True
        if self.thread is not None and self.thread.is_alive():
            try:
                self.queue.put(None, timeout=1)
            except queue.Full:
                self.error_callback("録音WAVの再復号終了を待っています。")
                return
            self.thread.join(timeout=30)
            if self.thread.is_alive():
                self.error_callback("録音WAVの再復号がまだ終了していません。RAWは保持しています。")
