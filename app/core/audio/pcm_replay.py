# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Disk-backed PCM history for sequential listening to overlapping calls."""
import math
import struct
import tempfile
import threading
import time
from core.audio.replay_spool import create_spool


class PcmReplayCall:
    # The speaker uses the same call scheduling interface as secret history.
    secret = False
    key = 0
    pending_search = False
    buffered = True

    def __init__(self, channel_id):
        self.channel_id = channel_id
        self.finished = self.closed = self.primed = False
        self.last_append_at = 0.0
        self.pending_bytes = 0
        self.options = {}
        self._stream = tempfile.TemporaryFile(prefix="std98-pcm-replay-")
        self._spool = create_spool(self._stream, True)
        self._read_offset = 0
        self._lock = threading.RLock()

    @property
    def queued(self):
        with self._lock:
            return math.ceil(self.pending_bytes / 7680)

    @property
    def ready(self):
        with self._lock:
            return not self.closed and self.pending_bytes > 0

    @property
    def has_output(self):
        return self.ready

    def append(self, pcm):
        with self._lock:
            if self.closed or self.finished:
                return
            if self._spool is not None and type(pcm) not in (bytes, bytearray):
                self._spool.close()
                self._spool = None
            if self._spool is not None:
                self._spool.append(pcm)
            else:
                self._stream.seek(0, 2)
                self._stream.write(struct.pack("<I", len(pcm)))
                self._stream.write(pcm)
            self.pending_bytes += len(pcm)
            self.last_append_at = time.monotonic()

    def finish(self):
        self.finished = True

    def playable(self, now, prefill_frames, flush_seconds):
        with self._lock:
            if not self.ready:
                return False
            self.primed |= (self.queued >= prefill_frames or self.finished
                            or now - self.last_append_at >= flush_seconds)
            return self.primed

    def take_pending(self):
        with self._lock:
            if not self.ready:
                return b""
            if self._spool is not None:
                pcm, next_offset = self._spool.peek()
                self._read_offset = self._spool.commit(next_offset)
                self.pending_bytes -= len(pcm)
                return pcm
            self._stream.seek(self._read_offset)
            size = struct.unpack("<I", self._stream.read(4))[0]
            pcm = self._stream.read(size)
            self._read_offset = self._stream.tell()
            self.pending_bytes -= len(pcm)
            if not self.pending_bytes:
                self._stream.seek(0)
                self._stream.truncate()
                self._read_offset = 0
            return pcm

    def release_decoder(self):
        pass

    def close(self, *, defer_decoder=False):
        with self._lock:
            if not self.closed:
                self.closed = True
                self.pending_bytes = 0
                if self._spool is not None:
                    self._spool.close()
                self._stream.close()
