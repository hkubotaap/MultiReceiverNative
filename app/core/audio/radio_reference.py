# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""無線機の受信音 (RALCWI): the radio's own decoded audio from a PC input, live and saved.

RALCWI speech cannot be decoded here yet. With the radio (e.g. ALINCO DJ-DP10) on
the same frequency and a ReSpeaker USB mic array at its speaker (the default; any
PC input works, e.g. the earphone output cabled to a line input), the audio
service plays that input as the channel's voice while a RALCWI call is received,
and saves it next to the call's .t98raw as ``<base>_radio.wav`` plus
``<base>_radio.json``: the input's sample clock against time.monotonic_ns() and
each recorded frame's RF time (rf_ns), so research tools can pair the received
bits with the radio's audio (research/ralcwi).

The input runs only while the option is on. A ring keeps the last PREROLL_SECONDS
so a saved call starts before its first received frame; POSTROLL_SECONDS more are
kept after the call ends (the radio's own decode delay).
"""
import json
import threading
import time
import wave
from collections import deque
from pathlib import Path

import numpy as np

PREROLL_SECONDS = 2.0
POSTROLL_SECONDS = 1.0
OUTPUT_RATE = 48000
# A channel's live monitor starts this far back and never queues more than
# MONITOR_MAX_SECONDS at once (the audio service's own buffer does the rest).
MONITOR_START_SECONDS = 0.1
MONITOR_MAX_SECONDS = 0.5
ANCHOR_INTERVAL_SECONDS = 0.5


# ReSpeaker (USB mic array) placed at the radio's speaker: the default input.
# The 6-channel firmware of the ReSpeaker USB Mic Array sends its processed
# (beamformed, noise-suppressed, auto-gain) audio on channel 0 and the raw
# microphones on channels 1-4. The auto gain moves the level within a call, so
# the raw first microphone is the default; "processed" is easier to listen to.
RESPEAKER_KEY = "respeaker"
DEFAULT_INPUT_KEY = "default"      # the PC's default input ("" = no radio connected)
RAW, PROCESSED = "raw", "processed"
# Host APIs tried for the ReSpeaker, best first (WDM-KS last: exclusive, fragile).
HOST_API_ORDER = ("Windows WASAPI", "MME", "Windows DirectSound", "Windows WDM-KS")

RADIO_RECORDING_LABEL = "無線機の受信音（音声入力からの録音・前後の余白を含む）"
INPUT_STALE_SECONDS = 2.0
STALE_INPUT_MESSAGE = "音声入力が停止しています。古い音を受信音として保存できません。"


def recorded_radio_path(raw_path, rec_dir=None):
    """Find only the radio WAV paired with this raw recording, including old flat layouts."""
    raw = Path(raw_path)
    candidates = []
    # A separately recovered reference keeps the original WAV and its evidence.
    for suffix in ("_radio_recovered.wav", "_radio.wav"):
        name = raw.stem + suffix
        paths = [raw.with_name(name)]
        if raw.parent.parent.name == "raw":
            paths.insert(0, raw.parent.parent.parent / "rec" / raw.parent.name / name)
            paths.append(raw.parent.parent.parent / "rec" / name)
        elif raw.parent.name == "raw":
            paths.insert(0, raw.parent.parent / "rec" / name)
        if rec_dir is not None:
            day = raw.stem[:8]
            if len(day) == 8 and day.isascii() and day.isdigit():
                paths.append(Path(rec_dir) / f"{day[:4]}-{day[4:6]}-{day[6:]}" / name)
            paths.append(Path(rec_dir) / name)
        candidates.extend(paths)
    return next((path for path in candidates if path.is_file()), None)


def radio_recording_problem(path):
    """Reject known stale/incomplete input clocks; legacy WAVs stay readable."""
    if path is None:
        return None
    sidecar = Path(path).with_suffix(".json")
    if not sidecar.is_file():
        return None
    try:
        info = json.loads(sidecar.read_text(encoding="utf-8-sig"))
        if not isinstance(info, dict):
            raise ValueError("invalid timing object")
        if not all(k in info for k in ("anchors", "frames", "first_sample", "sample_rate", "samples")):
            return None
        anchors = [r for r in info["anchors"] if isinstance(r, list) and len(r) == 2
                   and all(type(v) is int for v in r)]
        frames = [r[1] for r in info["frames"] if isinstance(r, list) and len(r) == 2 and type(r[1]) is int]
        rate, first, samples = info["sample_rate"], info["first_sample"], info["samples"]
        if not anchors or not frames or type(rate) is not int or rate <= 0 or type(first) is not int or type(samples) is not int:
            raise ValueError("missing sample clocks")
        begin_ns = anchors[0][1] + (first-anchors[0][0])*1e9/rate
        end_ns = anchors[-1][1] + (first+samples-anchors[-1][0])*1e9/rate
        rf_begin, rf_end = min(frames), max(frames)+80_000_000
        if end_ns < begin_ns or rf_begin < begin_ns-250_000_000 or rf_end > end_ns+250_000_000:
            return "無線機音声に受信時刻の音がありません（音声入力の停止・記録不足）。試験合成は会話の完全な復号ではありません。"
    except (OSError, TypeError, ValueError, KeyError):
        return "無線機音声の時刻情報を確認できません。録音終了後に選択し直してください。"
    return None


def read_recorded_radio(path):
    """Read the capture at its original sample rate; never substitute test synthesis."""
    with wave.open(str(path), "rb") as wav:
        if wav.getsampwidth() != 2 or wav.getnchannels() != 1 or wav.getcomptype() != "NONE":
            raise ValueError("無線機音声の録音形式が不正です（16bit PCM・モノラルが必要です）")
        rate, frames = wav.getframerate(), wav.getnframes()
        data = wav.readframes(frames)
    if rate <= 0 or frames == 0 or len(data) != frames * 2:
        raise ValueError("無線機音声の録音が空、または保存途中です。録音終了後に選択し直してください。")
    problem = radio_recording_problem(path)
    if problem:
        raise ValueError(problem)
    return np.frombuffer(data, "<i2").copy(), rate


def input_devices(sd):
    """[(label, key)] of the PC's audio inputs; key is stored in the audio settings."""
    out = []
    for index, device in enumerate(sd.query_devices()):
        if device.get("max_input_channels", 0) > 0:
            api = sd.query_hostapis(device["hostapi"])["name"]
            out.append((f"{device['name']} ({api})", f"{device['name']}|{api}"))
    return out


def _respeaker(sd):
    found = []
    for index, device in enumerate(sd.query_devices()):
        if device.get("max_input_channels", 0) > 0 and "respeaker" in device["name"].lower():
            api = sd.query_hostapis(device["hostapi"])["name"]
            rank = HOST_API_ORDER.index(api) if api in HOST_API_ORDER else len(HOST_API_ORDER)
            found.append((rank, index, device))
    if not found:
        raise ValueError("ReSpeakerが見つかりません（USBの接続を確認してください）")
    return min(found, key=lambda item: item[:2])[1:]


def resolve_device(sd, key, channel_mode=RAW):
    """(device index or None for the default input, channels to open, channel to use).

    ValueError if the stored input (or a ReSpeaker) is not connected.
    """
    if not key or key == DEFAULT_INPUT_KEY:
        return None, 1, 0
    if key == RESPEAKER_KEY:
        index, device = _respeaker(sd)
        channels = int(device["max_input_channels"])
        if channels >= 5:                 # processed + 4 raw microphones (+ playback)
            return index, channels, 0 if channel_mode == PROCESSED else 1
        return index, 1, 0
    name, _, api = key.partition("|")
    for index, device in enumerate(sd.query_devices()):
        if (device.get("max_input_channels", 0) > 0 and device["name"] == name
                and sd.query_hostapis(device["hostapi"])["name"] == api):
            return index, 1, 0
    raise ValueError(f"音声入力が見つかりません: {name}")


class _Resampler:
    """Streaming linear interpolation from the input rate to the speaker rate."""

    def __init__(self, rate_in, rate_out=OUTPUT_RATE):
        self.step = rate_in / rate_out
        self.position = 0.0          # next output sample, in input samples from history[0]
        self.history = None          # the previous chunk's last sample

    def __call__(self, samples):
        if self.history is None:     # start on the first sample: no click from zero
            self.history = samples[:1].astype(np.float32)
        data = np.concatenate((self.history, samples.astype(np.float32)))
        if len(data) < 2:
            return np.zeros(0, np.int16)
        points = np.arange(self.position, len(data) - 1, self.step)
        out = np.interp(points, np.arange(len(data)), data)
        self.position = (points[-1] + self.step if len(points) else self.position) - (len(data) - 1)
        self.history = data[-1:]
        return np.clip(np.round(out), -32768, 32767).astype(np.int16)


class _Saved:
    """One call's _radio.wav being written."""

    def __init__(self, path, rate, first_sample, info):
        self.path = Path(path)
        self.rate = rate
        self.first_sample = first_sample
        self.written = 0
        self.info = dict(info)
        self.bursts = []
        self.anchors = []
        self.finish_at = None
        self.keep = True
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.wav = wave.open(str(self.path), "wb")
        self.wav.setnchannels(1)
        self.wav.setsampwidth(2)
        self.wav.setframerate(rate)

    def note_burst(self, frame_index, rf_ns):
        """A frame of the call was recorded (frame_index in the .t98raw, its RF time)."""
        if isinstance(rf_ns, int):
            self.bursts.append([int(frame_index), rf_ns])

    def write(self, samples):
        self.wav.writeframes(samples.astype("<i2").tobytes())
        self.written += len(samples)

    def close(self):
        self.wav.close()
        sidecar = self.path.with_suffix(".json")
        if not self.keep:
            self.path.unlink(missing_ok=True)
            return
        sidecar.write_text(json.dumps({
            **self.info, "sample_rate": self.rate, "samples": self.written,
            "first_sample": self.first_sample,
            # [input sample index, time.monotonic_ns()] of the radio audio, and
            # [frame index in the .t98raw, rf_ns] of the received frames: same clock.
            "anchors": self.anchors, "frames": self.bursts}, ensure_ascii=False), encoding="utf-8")


class RadioInput:
    """The PC audio input carrying the radio's decoded audio."""

    def __init__(self, device_key="", sd=None, stream_factory=None, channel_mode=RAW):
        if sd is None:
            import sounddevice as sd
        self.device_key = device_key
        self.channel_mode = channel_mode
        device, channels, self.column = resolve_device(sd, device_key, channel_mode)
        info = sd.query_devices(device if device is not None else sd.default.device[0])
        self.rate = int(info["default_samplerate"])
        self.device_name = info["name"]
        self._lock = threading.Lock()
        self._blocks = deque()            # (first sample index, int16 samples) not yet handled
        self._ring = deque()              # the last PREROLL_SECONDS, same layout
        self._ring_samples = 0
        self.total = 0                    # samples captured so far
        self._anchor = None               # (sample index, monotonic_ns) of the latest block end
        self._last_anchor_at = 0
        self.overflows = 0
        self._saves = []
        self._monitors = {}               # channel -> [next sample index, _Resampler, last_at]
        self.error = None
        self._last_callback_at = time.monotonic()
        factory = stream_factory or (lambda **kw: sd.InputStream(**kw))
        try:
            self.stream = factory(device=device, channels=channels, dtype="int16", samplerate=self.rate,
                                  callback=self._callback)
        except Exception:
            if channels == 1:
                raise
            # A host API that offers fewer channels: the device's first (processed) one.
            self.column = 0
            self.stream = factory(device=device, channels=1, dtype="int16", samplerate=self.rate,
                                  callback=self._callback)
        self.stream.start()

    def _callback(self, indata, frames, time_info, status):
        now = time.monotonic_ns()
        latency = getattr(self.stream, "latency", 0.0) if hasattr(self, "stream") else 0.0
        with self._lock:
            self._last_callback_at = time.monotonic()
            if status and getattr(status, "input_overflow", False):
                self.overflows += 1
            first = self.total
            self._blocks.append((first, indata[:, self.column].copy()))
            self.total += frames
            # The block's last sample reached the PC about ``latency`` before now.
            self._anchor = (self.total, now - int(float(latency or 0.0) * 1e9))

    # --- saving -----------------------------------------------------------------
    def stalled(self, now=None):
        with self._lock:
            return (time.monotonic() if now is None else now)-self._last_callback_at > INPUT_STALE_SECONDS

    def begin(self, path, info):
        """Start a call's file with the kept pre-roll; returns a handle for note_burst/end."""
        if self.stalled():
            raise ValueError(STALE_INPUT_MESSAGE)
        with self._lock:
            self._drain_locked()
            first = max(self._ring[0][0] if self._ring else self.total,
                        self.total - int(PREROLL_SECONDS * self.rate))
            saved = _Saved(path, self.rate, first, {**info, "device": self.device_name,
                                                    "input_channel": self.column})
            for start, block in self._ring:
                if start + len(block) > first:
                    saved.write(block[max(0, first - start):])
            if self._anchor:
                saved.anchors.append(list(self._anchor))
            self._saves.append(saved)
            return saved

    def end(self, saved, keep):
        with self._lock:
            saved.keep = bool(keep)
            saved.finish_at = time.monotonic() + POSTROLL_SECONDS

    def _drain_locked(self):
        while self._blocks:
            first, block = self._blocks.popleft()
            self._ring.append((first, block))
            self._ring_samples += len(block)
            while self._ring and self._ring_samples - len(self._ring[0][1]) >= PREROLL_SECONDS * self.rate:
                self._ring_samples -= len(self._ring.popleft()[1])
            for saved in self._saves:
                saved.write(block)
        if self._anchor and self._anchor[1] - self._last_anchor_at >= ANCHOR_INTERVAL_SECONDS * 1e9:
            self._last_anchor_at = self._anchor[1]
            for saved in self._saves:
                saved.anchors.append(list(self._anchor))

    def service(self):
        """Write captured audio to the open files and close finished ones (call often)."""
        with self._lock:
            self._drain_locked()
            now = time.monotonic()
            done = [s for s in self._saves if s.finish_at is not None and now >= s.finish_at]
            self._saves = [s for s in self._saves if s not in done]
        for saved in done:
            try:
                saved.close()
            except OSError as exc:
                self.error = str(exc)

    # --- live monitor -----------------------------------------------------------
    def take(self, channel_id, *, mark_active=True):
        """The radio audio since this channel's last take, at 48 kHz (int16 bytes)."""
        if self.stalled():
            return b""
        with self._lock:
            self._drain_locked()
            state = self._monitors.get(channel_id)
            if state is None:
                state = self._monitors[channel_id] = [max(0, self.total - int(MONITOR_START_SECONDS * self.rate)),
                                                      _Resampler(self.rate), 0.0]
            start = max(state[0], self.total - int(MONITOR_MAX_SECONDS * self.rate))
            parts = [block[max(0, start - first):] for first, block in self._ring if first + len(block) > start]
            state[0] = self.total
            if mark_active:
                state[2] = time.monotonic()
        if not parts:
            return b""
        return state[1](np.concatenate(parts)).tobytes()

    def poll_monitors(self, quiet_seconds):
        """Drain audio between RF packets too, without extending the call's tail."""
        now = time.monotonic()
        with self._lock:
            monitors = [(channel, now - state[2] > quiet_seconds)
                        for channel, state in self._monitors.items()]
        for channel, ended in monitors:
            pcm = self.take(channel, mark_active=False)
            if ended:
                self.forget(channel)
            if pcm:
                yield channel, pcm

    def idle_monitors(self, quiet_seconds):
        """Channels whose last take is older than ``quiet_seconds`` (their call ended)."""
        now = time.monotonic()
        with self._lock:
            return [channel for channel, state in self._monitors.items() if now - state[2] > quiet_seconds]

    def forget(self, channel_id):
        with self._lock:
            self._monitors.pop(channel_id, None)

    def close(self):
        try:
            self.stream.stop()
            self.stream.close()
        except Exception:
            pass
        with self._lock:
            self._drain_locked()
            saves, self._saves = self._saves, []
        for saved in saves:
            try:
                saved.close()
            except OSError:
                pass


RETRY_SECONDS = 5.0


class RadioInputSwitch:
    """Opens, re-opens (device change) and closes the input as the audio settings say."""

    def __init__(self, opener=RadioInput):
        self.opener = opener
        self.input = None
        self.error = ""
        self._retry_at = 0.0

    def update(self, options, now):
        wanted = bool(options.get("radio_input", False))
        key = str(options.get("radio_input_device", RESPEAKER_KEY) or "")
        mode = PROCESSED if options.get("radio_input_channel") == PROCESSED else RAW
        if self.input is not None and (not wanted or self.input.device_key != key
                                       or self.input.channel_mode != mode):
            self.input.close()
            self.input = None
        if self.input is not None and callable(getattr(self.input, "stalled", None)) and self.input.stalled(now):
            self.input.close()
            self.input = None
            self.error = STALE_INPUT_MESSAGE
            self._retry_at = now + RETRY_SECONDS
        if wanted and self.input is None and now >= self._retry_at:
            try:
                self.input = self.opener(key, channel_mode=mode)
                self.error = ""
            except Exception as exc:          # no device, device busy, unsupported format
                self.error = f"無線機の受信音を取り込めません: {exc}"
                self._retry_at = now + RETRY_SECONDS
        if not wanted:
            self.error = ""
        if self.input is not None:
            self.input.service()
        return self.input

    def close(self):
        if self.input is not None:
            self.input.close()
            self.input = None


def frequency_matches(options, channel_id):
    """Whether this channel is the frequency the radio listens on (0 = any RALCWI call)."""
    wanted = int(options.get("radio_input_frequency", 0) or 0)
    if not wanted:
        return True
    frequency = options.get("frequencies", {}).get(str(channel_id), 0)
    try:
        return abs(float(frequency) - wanted) < 1.0
    except (TypeError, ValueError):
        return False
