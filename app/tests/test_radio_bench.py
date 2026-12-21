# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""無線機の接続: PC output to the radio microphone (test sound, safety) and the level meters."""
from types import SimpleNamespace

import numpy as np
import pytest

from core.audio import radio_bench
from core.audio.radio_bench import (LevelMeter, ProbeSound, default_output_conflict, output_devices,
                                    resolve_output, vowel_sound)


class FakeSd:
    CallbackStop = type("CallbackStop", (Exception,), {})

    def __init__(self, default_out=1):
        self.default = SimpleNamespace(device=[0, default_out])
        self.streams = []

    def query_devices(self, index=None, kind=None):
        devices = [{"name": "Line In", "hostapi": 0, "max_input_channels": 2, "max_output_channels": 0,
                    "default_samplerate": 48000},
                   {"name": "Speakers (Realtek(R) Audio)", "hostapi": 0, "max_input_channels": 0,
                    "max_output_channels": 2, "default_samplerate": 48000},
                   {"name": "USB Audio Device", "hostapi": 0, "max_input_channels": 0, "max_output_channels": 2,
                    "default_samplerate": 44100},
                   {"name": "Speakers (Realtek(R) Audio)", "hostapi": 1, "max_input_channels": 0,
                    "max_output_channels": 2, "default_samplerate": 48000}]
        if kind == "output":
            return devices[1]          # PortAudio's own default output
        return devices if index is None else devices[index]

    def query_hostapis(self, index):
        return {"name": ("MME", "Windows WASAPI")[index]}

    def OutputStream(self, **kw):
        stream = FakeStream(**kw)
        self.streams.append(stream)
        return stream


class FakeStream:
    def __init__(self, **kw):
        self.kw = kw
        self.aborted = False

    def start(self):
        pass

    def abort(self):
        self.aborted = True

    def close(self):
        pass


def test_output_list_and_resolve():
    sd = FakeSd()
    keys = [key for _, key in output_devices(sd)]
    assert keys == ["Speakers (Realtek(R) Audio)|MME", "USB Audio Device|MME",
                    "Speakers (Realtek(R) Audio)|Windows WASAPI"]
    assert resolve_output(sd, "USB Audio Device|MME") == 2
    with pytest.raises(ValueError):
        resolve_output(sd, "")
    with pytest.raises(ValueError):
        resolve_output(sd, "Gone|MME")


def test_default_speaker_is_refused_on_any_host_api():
    sd = FakeSd(default_out=1)
    assert default_output_conflict(sd, "USB Audio Device|MME") == ""
    assert "既定のスピーカー" in default_output_conflict(sd, "Speakers (Realtek(R) Audio)|MME")
    # the same endpoint through another host API is the same speaker
    assert "既定のスピーカー" in default_output_conflict(sd, "Speakers (Realtek(R) Audio)|Windows WASAPI")
    # aliases of the default output are hidden and refused
    alias = FakeSd()
    devices = alias.query_devices() + [{"name": "プライマリ サウンド ドライバー", "hostapi": 0, "max_input_channels": 0,
                                         "max_output_channels": 2, "default_samplerate": 48000}]
    alias.query_devices = lambda index=None, kind=None: devices if index is None else devices[index]
    assert all("プライマリ" not in key for _, key in output_devices(alias))
    assert "別名" in default_output_conflict(alias, "プライマリ サウンド ドライバー|MME")
    # sounddevice gives an indexable pair object (not a list); -1 = PortAudio's default
    pair = type("Pair", (), {"__getitem__": lambda self, i: (0, -1)[i]})()
    sd.default = SimpleNamespace(device=pair)
    assert "既定のスピーカー" in default_output_conflict(sd, "Speakers (Realtek(R) Audio)|MME")
    assert default_output_conflict(sd, "USB Audio Device|MME") == ""


def test_default_speaker_refused_under_wdm_ks_name():
    # WDM-KS names the UA-1G's speaker "デスクトップ スピーカー (UA-1G)"
    devices = [{"name": "スピーカー (UA-1G)", "hostapi": 0, "max_input_channels": 0, "max_output_channels": 2,
                "default_samplerate": 44100},
               {"name": "デスクトップ スピーカー (UA-1G)", "hostapi": 1, "max_input_channels": 0,
                "max_output_channels": 2, "default_samplerate": 48000}]
    sd = FakeSd(default_out=0)
    sd.query_devices = lambda index=None, kind=None: devices if index is None else devices[index]
    sd.query_hostapis = lambda index: {"name": ("MME", "Windows WDM-KS")[index]}
    assert "既定のスピーカー" in default_output_conflict(sd, "デスクトップ スピーカー (UA-1G)|Windows WDM-KS")


def test_vowel_level_and_fades():
    x = vowel_sound(48000, 1.0, -20.0)
    assert len(x) == 48000 and x.dtype == np.float32
    assert abs(20 * np.log10(np.abs(x).max()) + 20.0) < 0.01
    assert abs(x[0]) < 1e-3 and abs(x[-1]) < 1e-3


def test_level_meter_int16_and_float():
    meter = LevelMeter()
    assert meter.read() is None
    meter.feed(np.array([16384, -16384, 0, 32767], np.int16))
    r = meter.read()
    assert abs(r["peak_db"] - 20 * np.log10(32767 / 32768)) < 0.01
    assert r["clip_percent"] == 25.0
    meter.feed(np.full(100, 0.1, np.float32))
    r = meter.read()
    assert abs(r["rms_db"] + 20.0) < 0.01 and r["clip_percent"] == 0.0
    assert meter.read() is None


def test_test_sound_plays_then_stops_and_refuses_unsafe():
    sd = FakeSd()
    sound = ProbeSound("USB Audio Device|MME", 0.1, -20.0, sd)
    stream = sd.streams[-1]
    assert stream.kw["device"] == 2 and stream.kw["samplerate"] == 44100
    out = np.zeros((4096, 1), np.float32)
    stream.kw["callback"](out, 4096, None, None)
    assert np.abs(out).max() > 0.05
    with pytest.raises(FakeSd.CallbackStop):
        stream.kw["callback"](out, 4096, None, None)
    assert abs(sound.seconds_played - 0.1) < 1e-3
    stream.kw["finished_callback"]()
    assert sound.finished.is_set()
    sound.stop()
    assert stream.aborted
    with pytest.raises(ValueError, match="既定のスピーカー"):
        ProbeSound("Speakers (Realtek(R) Audio)|MME", 1, -20.0, sd)
    with pytest.raises(ValueError):
        ProbeSound("USB Audio Device|MME", 1, radio_bench.MAX_OUTPUT_DB + 1, sd)

