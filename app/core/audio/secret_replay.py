# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Disk-backed encrypted-call history, decoded at speaker speed after key search."""
import collections
import struct
import tempfile
import threading
import time
from core.audio.replay_spool import create_spool

from core.audio.voice_playback import VoicePlayback
from core.crypto.secret_key import valid_secret_key
from core.protocol.voice_gaps import MAX_FILLED_FRAMES
from ipc.message_schema import VoiceBurstPacket

# Opt-in: once a call plays live, give it the plain calls' jitter buffer and
# fill its lost bursts with concealment instead of skipping them.
LIVE_BUFFER_OPTION = "secret_live_buffer"


class SecretReplayCall:
    def __init__(self, channel_id, session_id, decoder_factory=VoicePlayback):
        self.channel_id = channel_id
        self.session_id = session_id
        self.key = 0
        self.secret = False
        self.finished = False
        self.pending_search = False
        self.closed = False
        self.options = {}
        self.written = self.read_count = 0
        self.primed = False          # jitter buffer filled (live buffer option)
        self.last_append_at = 0.0
        self._read_offset = 0
        self._stream = tempfile.TemporaryFile(prefix="std98-secret-replay-")
        self._spool = create_spool(self._stream, False)
        self._lock = threading.RLock()
        self._decoder_factory = decoder_factory
        self._decoder = None
        self._render_lock = threading.Lock()
        self._pending_out = collections.deque()   # rendered 80 ms pieces not played yet

    @property
    def queued(self):
        with self._lock:
            return self.written - self.read_count

    @property
    def ready(self):
        with self._lock:
            return not self.closed and self.secret and self.key > 0 and self.written > self.read_count

    @property
    def has_output(self):
        """Rendered pieces (lost-burst fill) still waiting for the speaker."""
        with self._lock:
            return not self.closed and bool(self._pending_out)

    @property
    def buffered(self):
        """Live buffer option is on for this call."""
        return bool(self.options.get(LIVE_BUFFER_OPTION, False))

    def playable(self, now, prefill_frames, flush_seconds):
        """May the speaker take the next piece now? Without the live buffer
        option: as soon as a burst is ready. With it: after ``prefill_frames``
        bursts are queued (or the transmission went quiet / ended)."""
        with self._lock:
            if self.has_output:
                return True
            if not self.ready:
                return False
            if not self.buffered:
                return True
            if not self.primed and (self.queued >= prefill_frames or self.finished
                                    or now - self.last_append_at >= flush_seconds):
                self.primed = True
            return self.primed

    def append(self, packet, options):
        payload = packet.encode()
        with self._lock:
            if self.closed or self.finished:
                return
            if self._spool is not None:
                self._spool.append(payload)
            else:
                self._stream.seek(0, 2)
                self._stream.write(struct.pack("<I", len(payload)))
                self._stream.write(payload)
            self.written += 1
            self.options = dict(options)
            self.last_append_at = time.monotonic()

    def set_key(self, key):
        with self._lock:
            if key > 0 and valid_secret_key(key):
                self.key = key

    def finish(self):
        with self._lock:
            self.finished = True

    def close(self, *, defer_decoder=False):
        with self._lock:
            if not self.closed:
                self.closed = True
                self._pending_out.clear()
                if self._spool is not None:
                    self._spool.close()
                self._stream.close()
        # A close from the receive thread must not free native state while the
        # preparation thread is decoding. That thread releases it on completion.
        if not defer_decoder:
            self.release_decoder()

    def release_decoder(self):
        if self._render_lock.acquire(blocking=False):
            try:
                self._drop_decoder()
            finally:
                self._render_lock.release()

    def _drop_decoder(self):
        decoder, self._decoder = self._decoder, None
        if decoder is not None and hasattr(decoder, "close"):
            decoder.close()

    def pop(self):
        with self._lock:
            if not self.ready:
                return None
            if self._spool is not None:
                payload, next_offset = self._spool.peek()
                packet = VoiceBurstPacket.decode(payload)
                self._read_offset = self._spool.commit(next_offset)
            else:
                self._stream.seek(self._read_offset)
                size = struct.unpack("<I", self._stream.read(4))[0]
                packet = VoiceBurstPacket.decode(self._stream.read(size))
                self._read_offset = self._stream.tell()
            self.read_count += 1
            return packet, self.key, dict(self.options)

    def take_pending(self):
        with self._lock:
            return self._pending_out.popleft() if self._pending_out else b""

    def render(self, item):
        with self._render_lock:
            if self.closed:
                return b""
            try:
                return self._render(item)
            finally:
                if self.closed:
                    self._drop_decoder()

    def _render(self, item):
        # Only the preparation thread constructs/uses this native decoder. It is
        # separate from the live recording decoder and keeps history in order.
        if self._decoder is None:
            self._decoder = self._decoder_factory()
            self._decoder.secret = True
        packet, key, options = item
        pcm, _ = self._decoder.decode(packet, key, options)
        hq = options.get("hq_resampler", True)
        missed = 0
        if options.get(LIVE_BUFFER_OPTION, False) and options.get("fill_lost_frames", True):
            try:
                missed = min(MAX_FILLED_FRAMES, max(0, int((packet.quality or {}).get("missed", 0) or 0)))
            except (TypeError, ValueError):
                missed = 0
        if not missed:
            return self._decoder.upsample(pcm, hq=hq)
        # As the live path: the lost bursts play before this one, one 80 ms
        # piece per speaker pass so other channels keep their timing. Upsample
        # in playing order: the resampler carries its history across calls, so
        # the fill must go through it before this burst (else a click per seam).
        fill = self._decoder.upsample(self._decoder.conceal_missing(missed, options), hq=hq)
        rendered = self._decoder.upsample(pcm, hq=hq)
        size = len(fill) // missed
        size -= size % 2
        pieces = [fill[i * size:(i + 1) * size] for i in range(missed)] if size else []
        if not pieces:
            return rendered
        with self._lock:
            if self.closed:
                return rendered
            self._pending_out.extend(pieces[1:] + [rendered])
        return pieces[0]
