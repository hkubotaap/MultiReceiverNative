# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""無線機の受信音 (RALCWI): the radio's audio from a PC input, played live and saved per call."""
import json
import time
import wave
from types import SimpleNamespace

import numpy as np
import pytest

from core.audio import radio_reference
from core.audio.radio_reference import RadioInput, RadioInputSwitch, frequency_matches
from core.audio.recordings import CallRecording, RecordingWorker
from ipc.message_schema import VoiceBurstPacket

RATE = 8000


class FakeSd:
    default = SimpleNamespace(device=[0, 1])

    def query_devices(self, index=None):
        devices = [{"name": "Line In", "hostapi": 0, "max_input_channels": 2, "default_samplerate": RATE},
                   {"name": "Speakers", "hostapi": 0, "max_input_channels": 0, "default_samplerate": 48000}]
        return devices if index is None else devices[index]

    def query_hostapis(self, index):
        return {"name": "MME"}


class FakeStream:
    latency = 0.0

    def __init__(self, **kw):
        self.callback = kw["callback"]
        self.kw = kw
        self.closed = False

    def start(self):
        pass

    def stop(self):
        pass

    def close(self):
        self.closed = True

    def feed(self, samples):
        self.callback(np.asarray(samples, np.int16).reshape(-1, 1), len(samples), None, None)


def open_input():
    streams = []
    source = RadioInput("Line In|MME", sd=FakeSd(),
                        stream_factory=lambda **kw: streams.append(FakeStream(**kw)) or streams[-1])
    return source, streams[0]


def test_device_list_and_lookup():
    assert radio_reference.input_devices(FakeSd()) == [("Line In (MME)", "Line In|MME")]
    with pytest.raises(ValueError):
        radio_reference.resolve_device(FakeSd(), "USB Mic|MME")


class RespeakerSd(FakeSd):
    """A ReSpeaker as Windows lists it: MME shows 6 (upmixed) channels, WASAPI the endpoint's own."""

    def __init__(self, wasapi_channels=2):
        self.devices = [{"name": "Microphone (Logitech)", "hostapi": 1, "max_input_channels": 1, "default_samplerate": 48000},
                        {"name": "ReSpeaker 4 Mic Array (UAC1.0)", "hostapi": 0, "max_input_channels": 6,
                         "default_samplerate": 44100},
                        {"name": "ReSpeaker 4 Mic Array (UAC1.0)", "hostapi": 1, "max_input_channels": wasapi_channels,
                         "default_samplerate": 48000}]

    def query_devices(self, index=None):
        return self.devices if index is None else self.devices[index]

    def query_hostapis(self, index):
        return {"name": ("MME", "Windows WASAPI")[index]}


def test_respeaker_is_found_on_its_native_host_api():
    assert radio_reference.resolve_device(RespeakerSd(), "respeaker") == (2, 1, 0)
    six = RespeakerSd(wasapi_channels=6)            # 6-channel firmware, 6-channel endpoint
    assert radio_reference.resolve_device(six, "respeaker", "raw") == (2, 6, 1)
    assert radio_reference.resolve_device(six, "respeaker", "processed") == (2, 6, 0)
    with pytest.raises(ValueError, match="ReSpeaker"):
        radio_reference.resolve_device(FakeSd(), "respeaker")


def test_respeaker_raw_microphone_is_the_channel_kept():
    streams = []
    source = RadioInput("respeaker", sd=RespeakerSd(wasapi_channels=6),
                        stream_factory=lambda **kw: streams.append(FakeStream(**kw)) or streams[-1])
    assert streams[0].kw["channels"] == 6
    block = np.zeros((480, 6), np.int16)
    block[:, 0], block[:, 1] = 7, 9                 # processed, raw microphone 1
    streams[0].callback(block, 480, None, None)
    assert set(np.frombuffer(source.take(1), np.int16)) == {9}
    source.close()


def test_switch_defaults_to_the_respeaker_and_reopens_on_channel_change():
    opened = []
    switch = RadioInputSwitch(lambda key, channel_mode: opened.append((key, channel_mode)) or SimpleNamespace(
        device_key=key, channel_mode=channel_mode, service=lambda: None, close=lambda: None))
    switch.update({"radio_input": True}, 0)
    switch.update({"radio_input": True, "radio_input_channel": "processed"}, 1)
    assert opened == [("respeaker", "raw"), ("respeaker", "processed")]


def test_saved_call_has_preroll_audio_and_timing(tmp_path, monkeypatch):
    monkeypatch.setattr(radio_reference, "POSTROLL_SECONDS", 0.0)
    source, stream = open_input()
    stream.feed(np.full(RATE * 3, 1))                # 3 s before the call: 2 s are kept
    saved = source.begin(tmp_path / "call_radio.wav", {"raw": "call.t98raw"})
    stream.feed(np.full(800, 2))
    saved.note_burst(0, 123)
    source.end(saved, keep=True)
    time.sleep(0.01)
    source.service()
    with wave.open(str(tmp_path / "call_radio.wav")) as wav:
        assert wav.getframerate() == RATE and wav.getnframes() == 2 * RATE + 800
    info = json.loads((tmp_path / "call_radio.json").read_text(encoding="utf-8"))
    assert info["raw"] == "call.t98raw" and info["first_sample"] == RATE
    assert info["frames"] == [[0, 123]] and info["anchors"][0][0] == 3 * RATE
    source.close()


def test_discarded_call_leaves_no_file(tmp_path, monkeypatch):
    monkeypatch.setattr(radio_reference, "POSTROLL_SECONDS", 0.0)
    source, stream = open_input()
    saved = source.begin(tmp_path / "short_radio.wav", {})
    stream.feed(np.ones(100))
    source.end(saved, keep=False)
    time.sleep(0.01)
    source.service()
    assert not list(tmp_path.iterdir())
    source.close()


def test_live_monitor_returns_new_audio_once_at_48k():
    source, stream = open_input()
    stream.feed(np.full(RATE, 100))
    first = np.frombuffer(source.take(5), np.int16)
    assert abs(len(first) - 0.1 * 48000) < 10          # starts 0.1 s back, not the whole second
    stream.feed(np.full(800, 100))
    second = np.frombuffer(source.take(5), np.int16)
    assert abs(len(second) - 0.1 * 48000) < 10 and np.all(second == 100)
    assert source.take(5) == b""
    source.close()


def test_switch_opens_reopens_and_reports_errors():
    opened = []

    def opener(key, channel_mode):
        if key == "missing":
            raise ValueError("no such input")
        opened.append(SimpleNamespace(device_key=key, channel_mode=channel_mode, service=lambda: None,
                                      close=lambda: None))
        return opened[-1]

    switch = RadioInputSwitch(opener)
    assert switch.update({"radio_input": False}, 0) is None
    assert switch.update({"radio_input": True, "radio_input_device": "a"}, 0) is opened[0]
    assert switch.update({"radio_input": True, "radio_input_device": "b"}, 1) is opened[1]
    assert switch.update({"radio_input": True, "radio_input_device": "missing"}, 2) is None
    assert "no such input" in switch.error
    assert switch.update({"radio_input": False}, 3) is None and switch.error == ""


def test_frequency_choice():
    options = {"frequencies": {"42": 351287500}, "radio_input_frequency": 351287500}
    assert frequency_matches(options, 42) and not frequency_matches(options, 17)
    assert frequency_matches({"radio_input_frequency": 0}, 17)


def ralcwi_packet(index, channel=42):
    return VoiceBurstPacket(index, channel, 0, 0, index, 1, bytes(36),
                            {"crc_ok": True, "parity_ok": True, "mode": 3, "csm": "200427022",
                             "codec": "ralcwi", "polarity_inverted": True, "rf_ns": 1000 + index})


def test_recorded_ralcwi_call_saves_the_radio_audio_beside_its_raw(tmp_path, monkeypatch):
    monkeypatch.setattr(radio_reference, "POSTROLL_SECONDS", 0.0)
    source, stream = open_input()
    worker = RecordingWorker()
    worker.radio_input = source
    options = {"data_dir": str(tmp_path), "recording": True, "frequencies": {"42": 351287500},
               "radio_input_frequency": 351287500}
    now = time.time()
    for index in range(5):
        stream.feed(np.full(640, index))
        worker.submit(ralcwi_packet(index), np.zeros(640, np.int16), options, now + index * 0.08)
    worker.close()
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline and not list(tmp_path.rglob("*_radio.json")):
        source.service()
        time.sleep(0.02)
    raw = next(tmp_path.rglob("*_ralcwi.t98raw"))
    sidecar = next(tmp_path.rglob("*_radio.json"))
    assert sidecar.name == raw.stem + "_radio.json"
    info = json.loads(sidecar.read_text(encoding="utf-8"))
    assert info["raw"] == raw.name and [f[1] for f in info["frames"]] == [1000, 1001, 1002, 1003, 1004]
    source.close()


def test_other_frequency_or_ambe_gets_no_radio_audio(tmp_path):
    source, _ = open_input()
    worker = RecordingWorker()
    worker.radio_input = source
    options = {"data_dir": str(tmp_path), "recording": True, "frequencies": {"17": 351131250},
               "radio_input_frequency": 351287500}
    worker.submit(ralcwi_packet(0, channel=17), np.zeros(640, np.int16), options, time.time())
    worker.close()
    source.close()
    assert list(tmp_path.rglob("*_ralcwi.t98raw")) and not list(tmp_path.rglob("*_radio.*"))


def test_call_recording_without_radio_is_unchanged(tmp_path):
    recording = CallRecording(tmp_path, ralcwi_packet(0), 351287500, time.time())
    assert recording.radio is None
    recording.write(ralcwi_packet(0), np.zeros(640, np.int16), time.time())
    recording.close()
