# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
#
# Based on tokuder-neurodec (https://github.com/tallcat4/tokuder-neurodec, commit fcd92e9, GPL-3.0-or-later,
# Copyright (C) the tokuder-neurodec authors). Modified in 2026 for MultiReceiverNative:
#   connection of the model to the receiver (live playback).
# Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
"""Live TOKUDER (ARIB STD-T99) voice for the audio service: frames -> 8 kHz PCM per channel.

Each voice packet of an STD-T99 channel carries its dewhitened frame (``frame_dw_hex``).
core.protocol.t99 reads RICH / SACCH / FACCH from it (caller, destination, name, emergency, end of
call) and its four TCH slots; core.protocol.tokuder_fec turns each slot into the 48 voice bits the
neural decoder takes. The decoder runs in a worker process (core.audio.tokuder_worker, PyTorch),
fed from a background thread so the audio loop never waits for inference; decoded audio is
collected on the next packet or idle tick of the channel (about one RF frame later).

A voice interval keeps its 20 ms time line: lost RF frames ("missed") and FACCH halves become
erased slots, which repeat the previous frame's bits (as the decoder was trained). A control-only
frame (end of call) or 0.3 s without frames ends the interval and flushes the decoder.
"""
import json
import os
import queue
import struct
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from core.protocol import t99 as t99_reference
from core.protocol import t99_native, tokuder_fec

# The frame parsing, the call's identity and the TCH code run in C (protocol_core, t99_core.c) when the
# library has them; the Python modules are the reference and the fallback.
NATIVE = t99_native.available()
t99 = t99_native if NATIVE else t99_reference
frames_to_info48 = t99_native.frames_to_info48 if NATIVE else tokuder_fec.frames_to_info48

LABEL = "TOKUDER（STD-T99 ニューラルデコーダー）"
WORKER = Path(__file__).with_name("tokuder_worker.py")
MODEL = "models/tokuder48_causal_v1.pt"
START_TIMEOUT_SECONDS = 120
CALL_GAP_SECONDS = 2.0       # a new call after this much silence
FLUSH_AFTER_SECONDS = 0.3    # an interval without frames is flushed after this
MAX_FILL_FRAMES = 25         # lost RF frames filled inside an interval (2 s); more starts a new one
END_WAIT_SECONDS = 0.25      # how long a call's end waits for its tail (so the recording keeps it)
RETRY_SECONDS = 30.0


def project_root():
    """The tokuder-neurodec folder (the PyTorch reference / fallback): TOKUDER_ROOT, vocoders/tokuder when it
    holds the package (the C decoder's weights may sit there alone), else ../tokuder-neurodec."""
    from core.audio.vocoder_paths import DISTRIBUTION, project_root as resolve
    for candidate in (os.environ.get("TOKUDER_ROOT"), DISTRIBUTION / "vocoders" / "tokuder",
                      DISTRIBUTION.parent / "tokuder-neurodec"):
        if candidate and (Path(candidate) / "tokuder_neurodec" / "model.py").is_file():
            return Path(candidate).resolve()
    return resolve("tokuder", "TOKUDER_ROOT", "tokuder-neurodec")


def python_command():
    chosen = os.environ.get("DCR_NEURAL_PYTHON")
    if chosen:
        return [chosen]
    from core.audio.vocoder_paths import bundled_python
    bundled = bundled_python()
    return [str(bundled)] if bundled is not None else [sys.executable]


def status():
    """None when a decoder can run (the C one, or the PyTorch one's files), else the reason (files only)."""
    if native_status() is None:
        return None
    root = project_root()
    if not (root / "tokuder_neurodec" / "model.py").is_file():
        return f"TOKUDERデコーダーがありません: {root}"
    if not (root / MODEL).is_file() or not (root / MODEL).with_suffix(".json").is_file():
        return f"TOKUDERのモデルがありません: {root / MODEL}"
    return None


class WorkerError(RuntimeError):
    pass


class Worker:
    """The tokuder_worker process; requests are serialized by the caller's thread."""

    def __init__(self, command=None, root=None, threads=None):
        problem = status() if root is None else None
        if problem:
            raise WorkerError(problem)
        self.log = tempfile.TemporaryFile(prefix="dcr-tokuder-")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        threads = threads or int(os.environ.get("DCR_TOKUDER_THREADS", "2"))
        self.process = subprocess.Popen(
            [*(command or python_command()), "-B", str(WORKER), "--root", str(root or project_root()),
             "--threads", str(threads)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log, creationflags=flags)
        timer = threading.Timer(START_TIMEOUT_SECONDS, self.process.kill)
        timer.start()
        try:
            line = self.process.stdout.readline().decode("utf-8", "replace").strip()
        finally:
            timer.cancel()
        try:
            self.info = json.loads(line) if line else {"error": "TOKUDERワーカーが応答せずに終了しました。" + self.tail()}
        except ValueError:
            self.info = {"error": f"TOKUDERワーカーの応答が不正です: {line[:200]}"}
        if not self.info.get("ready"):
            self.close()
            raise WorkerError(self.info.get("error") or "TOKUDERワーカーを起動できません。")

    def tail(self, size=600):
        try:
            self.log.seek(0)
            return " " + self.log.read().decode("utf-8", "replace")[-size:].strip()
        except (OSError, ValueError):
            return ""

    def _read(self, size):
        data = bytearray()
        while len(data) < size:
            block = self.process.stdout.read(size - len(data))
            if not block:
                raise WorkerError("TOKUDERワーカーが終了しました。" + self.tail())
            data.extend(block)
        return bytes(data)

    def push(self, call, info48, final):
        """info48 [n, 48] uint8 (n a multiple of 4) -> int16 samples now final."""
        info48 = np.ascontiguousarray(info48, np.uint8).reshape(-1, 48)
        self.process.stdin.write(b"P" + struct.pack("<IBI", call & 0xFFFFFFFF, bool(final), len(info48))
                                 + info48.tobytes())
        self.process.stdin.flush()
        count = struct.unpack("<I", self._read(4))[0]
        return np.frombuffer(self._read(2 * count), "<i2").astype(np.int16) if count else np.zeros(0, np.int16)

    def forget(self, call):
        self.process.stdin.write(b"X" + struct.pack("<I", call & 0xFFFFFFFF))
        self.process.stdin.flush()
        if self._read(1) != b"K":
            raise WorkerError("TOKUDERワーカーの応答が不正です。")

    def alive(self):
        return self.process.poll() is None

    def close(self):
        process = getattr(self, "process", None)
        if process is None:
            return
        try:
            if process.poll() is None:
                process.stdin.write(b"Q")
                process.stdin.flush()
                process.wait(timeout=2)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            process.kill()
        self.process = None


WEIGHTS = "tokuder48_causal_v1.tkw"


def weights_path():
    """The C decoder's weights (app/tools/export_tokuder_weights.py), or None."""
    from core.audio.vocoder_paths import DISTRIBUTION
    for candidate in (os.environ.get("TOKUDER_WEIGHTS"), DISTRIBUTION / "vocoders" / "tokuder" / WEIGHTS,
                      project_root() / WEIGHTS):
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    return None


_native_lib = []


def native_library():
    """tokuder_core (native_ui/src/tokuder_core.c) as a ctypes library, or None."""
    if not _native_lib:
        lib = None
        try:
            import ctypes
            folder = Path(__file__).resolve().parents[1] / "native"
            manifest = json.loads((folder / "tokuder_core.json").read_text(encoding="utf-8"))
            lib = ctypes.CDLL(str(folder / manifest["library"]))
            vp = ctypes.c_void_p
            lib.tk_model_load.restype = vp
            lib.tk_model_load.argtypes = [ctypes.c_char_p]
            lib.tk_model_free.argtypes = [vp]
            lib.tk_stream_new.restype = vp
            lib.tk_stream_new.argtypes = [vp, ctypes.c_uint64]
            lib.tk_stream_free.argtypes = [vp]
            lib.tk_stream_push.argtypes = [vp, vp, ctypes.c_int, vp, ctypes.c_int]
            lib.tk_stream_flush.argtypes = [vp, vp, ctypes.c_int]
        except (OSError, ValueError, KeyError, AttributeError):
            lib = None
        _native_lib.append(lib)
    return _native_lib[0]


def native_status():
    """None when the C decoder can run, else why not (files only)."""
    if os.environ.get("DCR_TOKUDER_NATIVE", "1") == "0":
        return "DCR_TOKUDER_NATIVE=0"
    if native_library() is None:
        return "tokuder_core.dll がありません"
    if weights_path() is None:
        return f"重み {WEIGHTS} がありません"
    return None


class NativeWorker:
    """The decoder in C, in this process: the same push / forget interface as Worker, no PyTorch.

    Each call has its own stream (state carried between pushes); calls run on the Decoder's thread, and
    the DLL call releases the GIL."""

    def __init__(self):
        import ctypes
        problem = native_status()
        if problem:
            raise WorkerError(problem)
        self.lib = native_library()
        self.model = self.lib.tk_model_load(str(weights_path()).encode("utf-8"))
        if not self.model:
            raise WorkerError(f"TOKUDERの重みを読み込めません: {weights_path()}")
        self.streams = {}
        self.info = {"ready": True, "model": "tokuder48_causal_v1", "backend": "C"}
        self._ctypes = ctypes

    def _stream(self, call):
        stream = self.streams.get(call)
        if stream is None:
            stream = self.streams[call] = self.lib.tk_stream_new(self.model, call & 0xFFFFFFFF)
        return stream

    def push(self, call, info48, final):
        info48 = np.ascontiguousarray(info48, np.uint8).reshape(-1, 48)
        stream = self._stream(call)
        buffer = np.zeros(160 * len(info48) + 512 + (160 * 4 if final else 0), np.float32)
        count = self.lib.tk_stream_push(stream, info48.ctypes.data, len(info48), buffer.ctypes.data, len(buffer))
        if count < 0:
            raise WorkerError("TOKUDERの出力バッファーが足りません。")
        parts = [buffer[:count]]
        if final:
            tail = np.zeros(160 * 4, np.float32)
            more = self.lib.tk_stream_flush(stream, tail.ctypes.data, len(tail))
            if more < 0:
                raise WorkerError("TOKUDERの出力バッファーが足りません。")
            parts.append(tail[:more])
            self.forget(call)
        pcm = np.concatenate(parts)
        return np.round(pcm * 32767.0).astype(np.int16)

    def forget(self, call):
        stream = self.streams.pop(call, None)
        if stream:
            self.lib.tk_stream_free(stream)

    def alive(self):
        return self.model is not None

    def close(self):
        for call in list(self.streams):
            self.forget(call)
        if self.model:
            self.lib.tk_model_free(self.model)
            self.model = None


def default_worker():
    """The C decoder when its library and weights are there, else the PyTorch worker process."""
    return NativeWorker() if native_status() is None else Worker()


class Decoder:
    """The worker behind a thread: submit() never blocks; results are taken per channel."""

    def __init__(self, worker_factory=None):
        self.worker_factory = worker_factory or default_worker
        self.jobs = queue.Queue()
        self.lock = threading.Lock()
        self.ready = {}            # channel -> list of int16 arrays
        self.finished = {}         # call -> threading.Event (set when its final job is done)
        self.error = None
        self.starting = False
        self.thread = None
        self.worker = None
        self.failed_at = None      # a failed start is retried after RETRY_SECONDS, not on every job

    def start(self):
        with self.lock:
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._run, name="tokuder-decoder", daemon=True)
                self.thread.start()

    def submit(self, channel, call, info48, final=False):
        self.start()
        event = None
        if final:
            event = self.finished.setdefault(call, threading.Event())
        self.jobs.put(("push", channel, call, info48, final))
        return event

    def drop(self, call):
        self.jobs.put(("drop", None, call, None, False))

    def take(self, channel):
        with self.lock:
            parts = self.ready.pop(channel, [])
        return np.concatenate(parts) if parts else np.zeros(0, np.int16)

    def channels_ready(self):
        with self.lock:
            return list(self.ready)

    def _ensure_worker(self):
        if self.worker is not None and self.worker.alive():
            return self.worker
        if self.failed_at is not None and time.monotonic() - self.failed_at < RETRY_SECONDS:
            return None
        self.starting = True
        try:
            self.worker = self.worker_factory()
            self.error, self.failed_at = None, None
        except (WorkerError, OSError) as exc:
            self.worker, self.error, self.failed_at = None, str(exc), time.monotonic()
        finally:
            self.starting = False
        return self.worker

    def _batch(self, first):
        """The first job plus everything queued behind it, consecutive pushes of a call merged."""
        jobs = [first]
        while True:
            try:
                jobs.append(self.jobs.get_nowait())
            except queue.Empty:
                break
        merged = []
        for job in jobs:
            last = merged[-1] if merged else None
            if (last is not None and job[0] == last[0] == "push" and job[2] == last[2] and not last[4]):
                merged[-1] = ("push", job[1], job[2], np.concatenate([last[3], job[3]]), job[4])
            else:
                merged.append(job)
        return merged

    def _run(self):
        while True:
            job = self.jobs.get()
            if job is None:
                return
            for kind, channel, call, info48, final in self._batch(job):
                worker = self._ensure_worker()
                try:
                    if kind == "drop":
                        if worker is not None:
                            worker.forget(call)
                        continue
                    if worker is None:
                        continue
                    pcm = worker.push(call, info48, final)
                    if len(pcm):
                        with self.lock:
                            self.ready.setdefault(channel, []).append(pcm)
                except (WorkerError, OSError, ValueError) as exc:
                    self.error = str(exc)
                    if self.worker is not None:
                        self.worker.close()
                    self.worker = None
                finally:
                    if final:
                        event = self.finished.pop(call, None)
                        if event is not None:
                            event.set()

    def close(self):
        self.jobs.put(None)
        if self.worker is not None:
            self.worker.close()
            self.worker = None


_call_ids = iter(range(1, 1 << 31))


@dataclass
class _Channel:
    info: t99.CallInfo = field(default_factory=t99.CallInfo)
    call: int | None = None          # the open voice interval's id in the decoder
    last_seen: float = 0.0
    previous: np.ndarray = field(default_factory=lambda: np.zeros(48, np.uint8))
    converter: object = None
    frames: int = 0
    erased: int = 0


class LiveTokuder:
    def __init__(self, decoder=None):
        self.decoder = decoder or Decoder()
        self.channels = {}

    # ------------------------------------------------------------------ calls
    def _open(self, state):
        state.call = next(_call_ids)
        state.previous = np.zeros(48, np.uint8)

    def _close(self, channel, state, wait=False):
        if state.call is None:
            return
        event = self.decoder.submit(channel, state.call, np.zeros((0, 48), np.uint8), final=True)
        state.call = None
        if wait and event is not None:
            event.wait(END_WAIT_SECONDS)

    def _push(self, channel, state, slots):
        """slots: four 72-bit arrays or None (erased)."""
        rows = np.zeros((len(slots), 48), np.uint8)
        known = [index for index, slot in enumerate(slots) if slot is not None]
        decoded = frames_to_info48(np.stack([slots[i] for i in known]))[0] if known else None
        lookup = dict(zip(known, decoded)) if known else {}
        for index in range(len(slots)):
            if index in lookup:
                state.previous = lookup[index]
            else:
                state.erased += 1
            rows[index] = state.previous
        state.frames += len(slots)
        self.decoder.submit(channel, state.call, rows)

    # ------------------------------------------------------------- packets
    def feed(self, packet, now):
        """One voice packet of a TOKUDER channel -> (int16 8 kHz PCM ready now, status text)."""
        channel = packet.channel_id
        quality = packet.quality or {}
        state = self.channels.get(channel)
        if state is None or now - state.last_seen > CALL_GAP_SECONDS:
            if state is not None:
                self._close(channel, state)
            state = self.channels[channel] = _Channel()
        state.last_seen = now
        bits = t99.frame_bits(quality.get("frame_dw_hex"))
        if bits is None:
            if state.call is not None:
                self._push(channel, state, [None] * t99.SLOTS)
            return self.decoder.take(channel), self.status(channel, "フレーム情報なし")
        frame = t99.parse(bits)
        source = state.info.source
        if NATIVE:
            state.info.apply(frame, now)
        else:
            state.info.sacch(frame.sacch, frame.sacch_mode, now)
            for coded in frame.facch:
                state.info.facch(coded, now)
        if source and state.info.source and state.info.source != source:   # another station: a new call
            self._close(channel, state)
        if frame.voice:
            missed = quality.get("missed", 0)
            missed = missed if type(missed) is int and missed > 0 else 0
            if state.call is not None and missed > MAX_FILL_FRAMES:
                self._close(channel, state)
            if state.call is None:
                self._open(state)
                state.info.ended = False
            elif missed:
                for _ in range(missed):
                    self._push(channel, state, [None] * t99.SLOTS)
            if state.info.codec not in (None, t99.CODEC_TOKUDER):
                # Another voice format: the TOKUDER model must not render it.
                self._push(channel, state, [None] * t99.SLOTS)
            else:
                self._push(channel, state, frame.tch)
        elif frame.control_only:
            self._close(channel, state, wait=True)   # end of call / data: the recording gets the tail
        elif state.call is not None:
            self._push(channel, state, [None] * t99.SLOTS)   # RICH unreadable inside a call
        return self.decoder.take(channel), self.status(channel)

    def status(self, channel, extra=""):
        state = self.channels.get(channel)
        if state is None:
            return "TOKUDER"
        if self.decoder.error:
            return f"TOKUDER（復号不可: {self.decoder.error[:120]}）"
        text = state.info.summary()
        if state.info.codec not in (None, t99.CODEC_TOKUDER):
            text += f"（音声方式 {state.info.codec}: 未対応）"
        elif self.decoder.starting:
            text += "（デコーダー起動中）"
        if extra:
            text += f"（{extra}）"
        return text

    def identity(self, channel):
        """The caller's device ID for recordings ("" until known)."""
        state = self.channels.get(channel)
        return state.info.source if state is not None else ""

    def call_quality(self, channel):
        state = self.channels.get(channel)
        if state is None:
            return {}
        info = state.info
        return {"t99": {key: value for key, value in (
            ("source", info.source), ("destination", info.destination), ("name", info.name),
            ("emergency", info.emergency), ("group", info.group), ("codec", info.codec)) if value not in ("", None)}}

    # ---------------------------------------------------------------- idle
    def idle(self, now):
        """(channel, pcm) decoded since the last packet; intervals without frames are flushed."""
        for channel, state in tuple(self.channels.items()):
            if state.call is not None and now - state.last_seen > FLUSH_AFTER_SECONDS:
                self._close(channel, state)
        for channel in self.decoder.channels_ready():
            pcm = self.decoder.take(channel)
            if len(pcm):
                yield channel, pcm
        for channel, state in tuple(self.channels.items()):
            if state.call is None and now - state.last_seen > CALL_GAP_SECONDS:
                del self.channels[channel]

    def upsample(self, channel, pcm, options):
        from core.audio.voice_playback import VoicePlayback
        state = self.channels.get(channel)
        if state is None:
            return VoicePlayback().upsample(pcm, 6, options.get("hq_resampler", True))
        if state.converter is None:
            state.converter = VoicePlayback()
        return state.converter.upsample(pcm, 6, options.get("hq_resampler", True))

    def prepare(self):
        """Start the worker ahead of the first call (an STD-T99 band is tuned)."""
        self.decoder.start()
        if self.decoder.worker is None and not self.decoder.starting and self.decoder.error is None:
            self.decoder.jobs.put(("drop", None, 0, None, False))   # makes the thread start the worker

    def forget(self, channel=None):
        for key in ([channel] if channel is not None else list(self.channels)):
            state = self.channels.pop(key, None)
            if state is not None and state.call is not None:
                self.decoder.drop(state.call)

    def close(self):
        self.forget()
        self.decoder.close()
