# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""無線機の接続: the PC's audio wired to the radio (DJ-DP10) for RALCWI bench work.

Two directions:
- radio speaker -> PC input: the radio's decoded audio (see radio_reference).
- PC output -> radio microphone: test sounds the radio encodes and, with VOX on,
  transmits (the encoder side of the codebook).

The output must never be the PC's default speaker: the receiver plays every
call there, and a call reaching the radio's microphone would key it through VOX.
"""
import threading

import numpy as np

from core.audio.radio_reference import resolve_device

MAX_OUTPUT_DB = -6.0          # highest test-sound level (dBFS peak) the GUI allows
DEFAULT_OUTPUT_DB = -20.0
CLIP_LEVEL = 0.999            # |sample| at or above this counts as clipped
METER_FLOOR_DB = -120.0

# Test vowel /a/: three formants (centre Hz, width Hz), a steady f0 with a light
# vibrato so the radio's VOX and encoder see speech-like input.
VOWEL_A = ((800, 90), (1200, 110), (2600, 160))
TEST_F0_HZ = 140.0


def _api(sd, device):
    return sd.query_hostapis(device["hostapi"])["name"]


# Host-API aliases that always follow the Windows default output (MME's sound
# mapper, DirectSound's primary driver): never a fixed radio connection.
DEFAULT_ALIASES = ("サウンド マッパー", "sound mapper", "プライマリ サウンド", "primary sound")


def is_default_alias(name):
    lowered = str(name).lower()
    return any(alias in lowered for alias in DEFAULT_ALIASES)


def output_devices(sd):
    """[(label, key)] of the PC's audio outputs; key "name|hostapi" as for inputs."""
    out = []
    for device in sd.query_devices():
        if device.get("max_output_channels", 0) > 0 and not is_default_alias(device["name"]):
            api = _api(sd, device)
            out.append((f"{device['name']} ({api})", f"{device['name']}|{api}"))
    return out


def resolve_output(sd, key):
    """Device index of a stored output key; ValueError if it is not connected."""
    name, _, api = str(key or "").partition("|")
    if not name:
        raise ValueError("無線機のマイクへ送る出力が選ばれていません")
    for index, device in enumerate(sd.query_devices()):
        if device.get("max_output_channels", 0) > 0 and device["name"] == name and _api(sd, device) == api:
            return index
    raise ValueError(f"音声出力が見つかりません: {name}")


def _same_endpoint(a, b):
    """Host APIs name one endpoint differently: MME truncates (31 chars), WDM-KS
    prefixes ("デスクトップ スピーカー (UA-1G)" for "スピーカー (UA-1G)")."""
    a, b = a.strip().lower(), b.strip().lower()
    n = min(len(a), len(b))
    return n >= 8 and (a[:n] == b[:n] or a in b or b in a)


def default_output_conflict(sd, key):
    """Why this output must not be used for the radio microphone, or "" if it is fine.

    The receiver plays calls on the default output; if that is the radio's
    microphone, every received call would be re-transmitted through VOX.
    """
    try:
        index = resolve_output(sd, key)
    except ValueError as exc:
        return str(exc)
    if is_default_alias(sd.query_devices(index)["name"]):
        return ("この出力（サウンド マッパー／プライマリ サウンド ドライバー）は、PCの既定のスピーカーの別名です。\n"
                "受信音声もそこで鳴るため、無線機用には実際の出力（KH3200V-Qなど）を選んでください。")
    # sd.default.device is an _InputOutputPair (indexable, not a list); -1 means
    # PortAudio's own default, which query_devices(kind="output") resolves.
    try:
        default = int(sd.default.device[1])
    except (TypeError, ValueError, IndexError):
        default = -1
    try:
        default_name = sd.query_devices(default)["name"] if default >= 0 else sd.query_devices(kind="output")["name"]
    except Exception:
        return ""
    if index == default or _same_endpoint(sd.query_devices(index)["name"], default_name):
        return ("この出力はPCの既定のスピーカーです。受信音声もここで鳴るため、無線機のマイクに入ると\n"
                "VOXで送信してしまいます。無線機用には別の出力（USBオーディオなど）を使ってください。")
    return ""


def vowel_sound(rate, seconds, level_db, f0=TEST_F0_HZ, formants=VOWEL_A):
    """float32 mono vowel with 20 ms fades; peak exactly ``level_db`` dBFS."""
    n = int(round(seconds * rate))
    if n <= 0:
        return np.zeros(0, np.float32)
    t = np.arange(n) / rate
    f0_track = f0 * (1 + 0.03 * np.sin(2 * np.pi * 5.5 * t))
    phase = 2 * np.pi * np.cumsum(f0_track) / rate
    x = np.zeros(n)
    for h in range(1, 60):
        f = h * f0_track
        gain = sum(np.exp(-.5 * ((f - c) / w) ** 2) for c, w in formants) / h ** .5
        gain = np.where(f < min(3800.0, rate / 2 - 200), gain, 0.0)
        if not gain.any():
            break
        x += gain * np.sin(h * phase)
    fade = min(n // 2, int(0.02 * rate))
    if fade:
        ramp = np.linspace(0.0, 1.0, fade)
        x[:fade] *= ramp
        x[-fade:] *= ramp[::-1]
    x *= 10 ** (level_db / 20) / max(float(np.max(np.abs(x))), 1e-12)
    return x.astype(np.float32)


def level_db(value):
    return float(20 * np.log10(value)) if value > 0 else METER_FLOOR_DB


class LevelMeter:
    """Peak / RMS / clipped share of the blocks seen since the last read (thread-safe)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._reset()

    def _reset(self):
        self._peak = 0.0
        self._square = 0.0
        self._count = 0
        self._clipped = 0

    def feed(self, samples):
        raw = np.asarray(samples)
        x = raw.astype(np.float32)
        if np.issubdtype(raw.dtype, np.integer):
            x /= 32768.0
        if not x.size:
            return
        a = np.abs(x)
        with self._lock:
            self._peak = max(self._peak, float(a.max()))
            self._square += float(np.dot(x, x))
            self._count += x.size
            self._clipped += int(np.count_nonzero(a >= CLIP_LEVEL))

    def read(self):
        """{"peak_db", "rms_db", "clip_percent"} or None if nothing arrived."""
        with self._lock:
            if not self._count:
                return None
            out = {"peak_db": level_db(self._peak),
                   "rms_db": level_db((self._square / self._count) ** .5),
                   "clip_percent": 100.0 * self._clipped / self._count}
            self._reset()
        return out


class InputMeter:
    """Opens the radio input (same choice as 無線機の受信音) only to show its level."""

    def __init__(self, device_key, channel_mode, sd=None):
        if sd is None:
            import sounddevice as sd
        device, channels, self.column = resolve_device(sd, device_key, channel_mode)
        info = sd.query_devices(device if device is not None else sd.default.device[0])
        self.rate = int(info["default_samplerate"])
        self.meter = LevelMeter()
        self.stream = sd.InputStream(device=device, channels=channels, dtype="int16", samplerate=self.rate,
                                     callback=self._callback)
        self.stream.start()

    def _callback(self, indata, frames, time_info, status):
        self.meter.feed(indata[:, self.column])

    def close(self):
        try:
            self.stream.stop()
            self.stream.close()
        except Exception:
            pass


class ProbeSound:
    """Plays one test vowel to the radio-microphone output; stop() ends it at once."""

    def __init__(self, device_key, seconds, level_db, sd=None, on_done=None):
        if sd is None:
            import sounddevice as sd
        conflict = default_output_conflict(sd, device_key)
        if conflict:
            raise ValueError(conflict)
        if level_db > MAX_OUTPUT_DB:
            raise ValueError(f"試験音は {MAX_OUTPUT_DB:.0f} dBFS 以下にしてください")
        device = resolve_output(sd, device_key)
        self.rate = int(sd.query_devices(device)["default_samplerate"])
        self.signal = vowel_sound(self.rate, seconds, level_db)
        self.position = 0
        self.meter = LevelMeter()
        self.finished = threading.Event()
        self._on_done = on_done
        self._stop = getattr(sd, "CallbackStop", StopIteration)
        self.stream = sd.OutputStream(device=device, channels=1, dtype="float32", samplerate=self.rate,
                                      callback=self._callback, finished_callback=self._finished)
        self.stream.start()

    def _callback(self, outdata, frames, time_info, status):
        chunk = self.signal[self.position:self.position + frames]
        outdata[:len(chunk), 0] = chunk
        outdata[len(chunk):, 0] = 0.0
        self.position += len(chunk)
        self.meter.feed(chunk)
        if len(chunk) < frames:
            raise self._stop

    def _finished(self):
        self.finished.set()
        if self._on_done:
            self._on_done()

    @property
    def seconds_played(self):
        return self.position / self.rate

    def stop(self):
        try:
            self.stream.abort()
            self.stream.close()
        except Exception:
            pass
        self.finished.set()
