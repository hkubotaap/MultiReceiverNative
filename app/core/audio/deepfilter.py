# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""AI noise suppression for the speaker output: DeepFilterNet3 (48 kHz, streaming).

The model (app/vendor/deepfilternet/denoiser_model.onnx, MIT/Apache-2.0;
STD_T98_DEEPFILTER_MODEL overrides the path) takes one 10 ms hop at a time and
returns its recurrent state, so a stream is processed in order with a fixed
30 ms delay and no lookahead buffering of its own. It removes background noise
(engines, wind, hiss); it does not repair the AMBE codec sound itself.

DeepFilterNet treats a very quiet input as noise and silences it (a weak call
mixed at a low level vanished completely), so the input is levelled to a speech
level first and the same gain is undone on the output, sample-aligned with the
model delay. The output therefore keeps the level the mixer gave it.
"""
import os
import threading
from concurrent.futures import ThreadPoolExecutor

import numpy as np

SAMPLE_RATE = 48000
HOP = 480
STATE_SIZE = 45304
DELAY = 1440                  # model output delay in samples (30 ms)
_APP = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MODEL_PATH = os.environ.get("STD_T98_DEEPFILTER_MODEL") or os.path.join(
    _APP, "vendor", "deepfilternet", "denoiser_model.onnx")
NO_ATTEN_LIMIT_DB = 100.0     # 100 dB = remove noise fully (the deep-filter CLI default)
# Levelling lifts only quiet audio, to at least speech level; normal levels pass
# unchanged (the model's own level behaviour is what was listened to). The
# loudest 20 ms of each 80 ms block sets the level; it decays slowly through
# pauses, a louder onset lowers the gain at once, and the gain never pushes a
# block past 90 % of full scale.
TARGET_RMS = 2000.0
LEVEL_FLOOR = 8.0             # below this the block is digital silence: keep the level
LEVEL_DECAY = 0.99            # per block (80 ms): about -1 dB/s
MIN_GAIN, MAX_GAIN = 1.0, 100.0   # up to +40 dB: a weak call can sit near -65 dBFS in the mix
PEAK_LIMIT = 0.9 * 32767
LEVEL_BLOCK = 3840            # the levelling step (80 ms), as the live output hands it blocks
# Offline (a whole recording, 記録確認ツール): segments run in parallel, each started
# PREROLL early so its recurrent state has settled (matches one sequential pass to
# about -70 dB). The first segment is short so playback can start at once.
OFFLINE_WORKERS = max(1, min(4, (os.cpu_count() or 2) // 3))   # leave the receiver its cores
OFFLINE_PREROLL = 24000       # 0.5 s
OFFLINE_FIRST = 24000         # 0.5 s
OFFLINE_MIN_SEGMENT = 96000   # 2 s

_lock = threading.Lock()
_session = None
_load_error = None


def _load():
    global _session, _load_error
    with _lock:
        if _session is None and _load_error is None:
            try:
                import onnxruntime as ort
                opts = ort.SessionOptions()
                opts.intra_op_num_threads = 1      # one stream; keep the receiver's cores free
                opts.inter_op_num_threads = 1
                opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
                _session = ort.InferenceSession(MODEL_PATH, opts, providers=["CPUExecutionProvider"])
            except Exception as exc:   # missing onnxruntime / model file
                _load_error = f"{type(exc).__name__}: {exc}"
    return _session


def available():
    return _load() is not None


def load_error():
    _load()
    return _load_error


class _Leveller:
    """Lift-only gain for each block of a stream (see the levelling notes above)."""

    def __init__(self):
        self.level = None                                   # set by the first sound
        self.gain = 1.0

    def gains(self, x):
        frames = x[: len(x) // 960 * 960].reshape(-1, 960)
        loudest = float(np.sqrt((frames ** 2).mean(axis=1)).max()) if len(frames) else 0.0
        if loudest > LEVEL_FLOOR:
            self.level = loudest if self.level is None else max(loudest, self.level * LEVEL_DECAY)
        target = 1.0 if self.level is None else float(np.clip(TARGET_RMS / self.level, MIN_GAIN, MAX_GAIN))
        peak = float(np.abs(x).max()) if len(x) else 0.0
        if peak > 0:
            target = max(MIN_GAIN, min(target, PEAK_LIMIT / peak))
        if target <= self.gain:
            ramp = np.full(len(x), target, dtype=np.float32)       # louder onset: lower at once
        else:
            ramp = np.linspace(self.gain, target, len(x), endpoint=False, dtype=np.float32)
        self.gain = target
        return ramp


class DeepFilter:
    """One continuous mono 48 kHz int16 stream. ``process`` returns as many
    samples as it is given, delayed by DELAY + HOP; ``flush`` returns the delayed
    tail (feeding silence), so the end of a talk spurt is heard at once."""

    def __init__(self, atten_lim_db=NO_ATTEN_LIMIT_DB):
        self._session = _load()
        if self._session is None:
            raise RuntimeError(f"DeepFilterNet is unavailable: {_load_error}")
        self._state = np.zeros(STATE_SIZE, dtype=np.float32)
        self._atten = np.array(atten_lim_db, dtype=np.float32)
        self._pending = np.zeros(0, dtype=np.float32)       # input not yet a full hop (levelled)
        self._gains = np.ones(DELAY, dtype=np.float32)      # gain of each input sample still inside the model
        self._out = np.zeros(HOP, dtype=np.float32)         # one hop of slack: output length == input length
        self._leveller = _Leveller()

    def _run(self, x, gains):
        """Feed levelled samples ``x`` (float, PCM units) with their gains; append to output."""
        self._pending = np.concatenate([self._pending, x])
        self._gains = np.concatenate([self._gains, gains])
        hops = len(self._pending) // HOP
        if not hops:
            return
        outs = []
        for k in range(hops):
            frame = self._pending[k * HOP:(k + 1) * HOP] / 32768.0
            y, self._state, _lsnr = self._session.run(
                None, {"input_frame": frame, "states": self._state, "atten_lim_db": self._atten})
            outs.append(y)
        done = hops * HOP
        y = np.concatenate(outs) * 32768.0
        # Output sample n is input sample n - DELAY: undo that sample's gain.
        y /= self._gains[:done]
        self._gains = self._gains[done:]
        self._pending = self._pending[done:]
        self._out = np.concatenate([self._out, y])

    def _take(self, n):
        out, self._out = self._out[:n], self._out[n:]
        if len(out) < n:
            out = np.concatenate([out, np.zeros(n - len(out), dtype=np.float32)])
        return np.clip(np.rint(out), -32768, 32767).astype("<i2").tobytes()

    def process(self, pcm):
        x = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
        if not len(x):
            return b""
        gains = self._leveller.gains(x)
        self._run(x * gains, gains)
        return self._take(len(x))

    def flush(self):
        """The delayed tail of what was processed (about 40 ms), pushed out with silence."""
        tail = len(self._out) + len(self._pending) + DELAY
        n = -(-(len(self._pending) + DELAY) // HOP) * HOP - len(self._pending)
        self._run(np.zeros(n, dtype=np.float32), np.full(n, self._leveller.gain, dtype=np.float32))
        out = self._take(min(tail, len(self._out)))
        self._out = np.zeros(HOP, dtype=np.float32)   # the rest is processed silence; restore the slack
        return out


class OfflineDenoiser:
    """A recording known ahead of playback (記録確認ツール). Audio is added in blocks as
    it is decoded; ``emit`` yields the enhanced audio (int16) in order, aligned with
    the input (the model delay removed), so all pieces join to exactly what was added.

    Each emit splits the new audio into segments computed in parallel. A segment
    starts OFFLINE_PREROLL early so its recurrent state has settled (one sequential
    pass is matched to about -70 dB), and it reads DELAY past its end, so the last
    DELAY samples wait for the next block (or ``final``). The first segment of each
    emit is short, so playback begins within about a quarter second and never waits
    for a whole block."""

    def __init__(self, atten_lim_db=NO_ATTEN_LIMIT_DB, workers=None):
        self._session = _load()
        if self._session is None:
            raise RuntimeError(f"DeepFilterNet is unavailable: {_load_error}")
        self._atten = np.array(atten_lim_db, dtype=np.float32)
        self._workers = workers or OFFLINE_WORKERS
        self._leveller = _Leveller()
        self._base = 0                                  # global index of _feed[0] / _gains[0]
        self._feed = np.zeros(0, dtype=np.float32)      # levelled input, ±1 scale
        self._gains = np.zeros(0, dtype=np.float32)
        self._done = 0                                  # output emitted up to this global index
        self._carry = np.zeros(0, dtype=np.float32)     # input not yet a full levelling block

    def add(self, pcm):
        x = np.concatenate([self._carry, np.asarray(pcm, dtype=np.float32)])
        whole = len(x) // LEVEL_BLOCK * LEVEL_BLOCK
        self._carry = x[whole:]
        self._append(x[:whole])

    def _append(self, x):
        if not len(x):
            return
        gains = np.concatenate([self._leveller.gains(x[i:i + LEVEL_BLOCK]) for i in range(0, len(x), LEVEL_BLOCK)])
        self._feed = np.concatenate([self._feed, x * gains / 32768.0])
        self._gains = np.concatenate([self._gains, gains])

    def _job(self, feed, base, a, b):
        start = max(base, a - OFFLINE_PREROLL) if a else 0
        state = np.zeros(STATE_SIZE, dtype=np.float32)
        outs = []
        for i in range(start - base, b - base + DELAY, HOP):
            frame = feed[i:i + HOP]
            if len(frame) < HOP:
                frame = np.pad(frame, (0, HOP - len(frame)))
            y, state, _lsnr = self._session.run(None, {"input_frame": frame, "states": state,
                                                       "atten_lim_db": self._atten})
            outs.append(y)
        # Output sample j of this run is input sample start + j - DELAY.
        return np.concatenate(outs)[a - start + DELAY:b - start + DELAY] * 32768.0

    def emit(self, final=False):
        if final:
            self._append(self._carry)
            self._carry = np.zeros(0, dtype=np.float32)
        end = self._base + len(self._feed)
        limit = end if final else end - DELAY
        if limit <= self._done:
            return
        feed = np.concatenate([self._feed, np.zeros(DELAY + HOP, dtype=np.float32)]) if final else self._feed
        base, gains = self._base, self._gains
        bounds = [(self._done + a, self._done + b) for a, b in _segments(limit - self._done, self._workers)]
        pool = ThreadPoolExecutor(max_workers=self._workers, thread_name_prefix="deepfilter")
        try:
            futures = [pool.submit(self._job, feed, base, a, b) for a, b in bounds]
            for (a, b), future in zip(bounds, futures):
                y = future.result() / gains[a - base:b - base]
                self._done = b
                yield np.clip(np.rint(y), -32768, 32767).astype(np.int16)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)   # abandoned (a newer playback): stop the rest
        keep = max(self._base, self._done - OFFLINE_PREROLL)    # the next segment's preroll
        self._feed, self._gains = self._feed[keep - self._base:], self._gains[keep - self._base:]
        self._base = keep


def _segments(n, workers):
    """[(start, end)] covering n samples: a short first one, so the audio that plays
    next is ready soonest, then about one per worker, at least OFFLINE_MIN_SEGMENT long."""
    if n <= 0:
        return []
    head = min(n, OFFLINE_FIRST)
    rest = n - head
    size = max(OFFLINE_MIN_SEGMENT, -(-rest // max(1, workers)))
    size = -(-size // HOP) * HOP
    return ([(0, head)] if head else []) + [(a, min(a + size, n)) for a in range(head, n, size)]


def denoise_offline(pcm, atten_lim_db=NO_ATTEN_LIMIT_DB, workers=None):
    """A whole recording (int16, 48 kHz) at once: the enhanced pieces, in order."""
    denoiser = OfflineDenoiser(atten_lim_db, workers)
    denoiser.add(pcm)
    yield from denoiser.emit(final=True)
