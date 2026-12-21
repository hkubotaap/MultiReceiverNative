# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import json
import time
import wave

import numpy as np
import pytest

import key_tool as k
from ambe_voice_window import AmbeVoiceWindow
from test_key_tool_anatomy import open_capture, show, voice
from test_ambe_voice_analysis import raw_info, encrypted_burst


def received_frame(secret=False, key=None):
    blocks = encrypted_burst(key).blocks if key is not None else (raw_info(),) * 4
    bits = ["".join(f"{byte:08b}" for byte in block) for block in blocks]
    return voice(tch1_bits="".join(bits[:2]), tch2_bits="".join(bits[2:]),
                 sacch={"crcOK": True, "callStat": int(secret), "userCode": 7, "makerCode": 3})


def ready(window, key=None, frame=None):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        window.update()
        result = window._result
        if result and (key is None or result["key"] == key) and (frame is None or result["frame"] == frame):
            return result
        time.sleep(.01)
    pytest.fail(window.status.cget("text"))


class FakePlayer:
    available = True
    playing = False
    def load(self, pcm, rate):
        self.pcm, self.rate = np.array(pcm), rate
    def play(self):
        self.playing = True
    def stop(self):
        self.playing = False
    def close(self):
        self.playing = False


def test_anatomy_opens_a_research_view_with_the_parent_trial_key(open_capture, monkeypatch):
    anatomy = open_capture([received_frame(secret=True, key=123)])
    monkeypatch.setattr(anatomy.master, "keyvar", k.tk.StringVar(anatomy.master, "123"), raising=False)
    # A new anatomy inherits KeyTool.keyvar, just as the actual listening UI does.
    anatomy = open_capture([received_frame(secret=True, key=123)])
    show(anatomy, 0)
    assert str(anatomy.voice_button.cget("state")) == "normal"
    anatomy._open_voice_analysis()
    window = anatomy._voice_window
    window.withdraw()
    result = ready(window, key=123)
    assert window.key_var is anatomy.master.keyvar
    assert all(t["formats"]["INFO49_after_key"] == "0" * 49 for t in result["blocks"])
    assert len(window.blocks.get_children()) == 4
    assert len(window.parameters.get_children()) == 9
    assert "解除候補" in window.status.cget("text")
    assert "PN49" in window.bit_text.get("1.0", "end")
    assert "DIBIT36" in window.bit_text.get("1.0", "end")
    assert window.bit_text.tag_ranges("field")
    assert not hasattr(anatomy, "csm_view")


def test_selecting_a_quantizer_marks_its_distributed_info_bits(open_capture):
    anatomy = open_capture([received_frame()])
    show(anatomy, 0)
    anatomy._open_voice_analysis()
    window = anatomy._voice_window
    window.withdraw()
    ready(window)
    window.parameters.selection_set("b3")
    window._show_field()
    text = window.parameter_text.get("1.0", "end")
    assert "b3 = 0 / 9bit" in text and "PRBA" in text
    assert "INFO49 p の取得順" in text and "秘話PN196の位置" in text
    ranges = window.bit_text.tag_ranges("field")
    marked = sum(len(window.bit_text.get(a, b)) for a, b in zip(ranges[::2], ranges[1::2]))
    assert marked == 9
    window.blocks.selection_set("2")
    window._show_block()
    assert "PN位置: 196bit中の98〜146" in window.bit_text.get("1.0", "end")


def test_key_change_discards_the_old_analysis_and_stops_playback(open_capture, monkeypatch):
    monkeypatch.setattr(k, "SeekPlayer", FakePlayer)
    anatomy = open_capture([received_frame(secret=True, key=42)])
    show(anatomy, 0)
    anatomy._open_voice_analysis()
    window = anatomy._voice_window
    window.withdraw()
    previous = ready(window)
    window._play("frame")
    assert window._player.playing
    token = window._generation
    window.key_var.set("42")
    assert not window._player.playing and window._result is None
    assert all(str(button.cget("state")) == "disabled" for button in window.output_buttons)
    window._queue.put((token, previous, None))
    result = ready(window, key=42)
    assert all(t["formats"]["INFO49_after_key"] == "0" * 49 for t in result["blocks"])
    window.key_var.set("32768")
    window._request()
    assert "0〜32767" in window.status.cget("text")
    assert window._result is None


def test_audition_uses_exact_selected_pcm_and_export_is_reproducible(open_capture, monkeypatch, tmp_path):
    monkeypatch.setattr(k, "SeekPlayer", FakePlayer)
    anatomy = open_capture([received_frame(), received_frame()])
    show(anatomy, 1)
    anatomy._open_voice_analysis()
    window = anatomy._voice_window
    window.withdraw()
    result = ready(window, frame=1)
    window.blocks.selection_set("3")
    window._play("block")
    np.testing.assert_array_equal(window._player.pcm, result["blocks"][3]["pcm"])
    assert len(window._player.pcm) == 160 and window._player.rate == 8000
    window._play("frame")
    np.testing.assert_array_equal(window._player.pcm, result["selected_pcm"])
    window._play("context")
    np.testing.assert_array_equal(window._player.pcm, result["context_pcm"])
    wav_path, json_path = tmp_path / "audio.wav", tmp_path / "trace.json"
    paths = iter((str(wav_path), str(json_path)))
    monkeypatch.setattr("ambe_voice_window.filedialog.asksaveasfilename", lambda **kwargs: next(paths))
    window._export_wav()
    window._export_trace()
    with wave.open(str(wav_path)) as stream:
        assert stream.getframerate() == 8000 and stream.getnframes() == 640
        assert stream.readframes(640) == result["selected_pcm"].astype("<i2").tobytes()
    report = json.loads(json_path.read_text(encoding="utf-8"))
    assert report["frame"] == 1 and report["key"] == 0
    assert report["blocks"][3]["pn196_range"] == [147, 195]
    assert (tmp_path / "trace_block1_DIBIT36_received.bin").read_bytes() == raw_info()
    assert (tmp_path / "trace_block4_INFO49_after_key.bin").read_bytes() == bytes(7)


def test_parent_frame_selection_and_file_switch_do_not_leave_stale_audio(open_capture):
    anatomy = open_capture([received_frame(), received_frame()])
    show(anatomy, 0)
    anatomy._open_voice_analysis()
    window = anatomy._voice_window
    window.withdraw()
    ready(window, frame=0)
    anatomy.framelist.selection_clear(0, "end")
    anatomy.framelist.selection_set(1)
    window._follow_frame()
    ready(window, frame=1)
    anatomy._on_file(None)
    assert window._closed and not window.winfo_exists()
    assert anatomy._voice_window is None


@pytest.mark.parametrize("frame", [voice(), voice(rich={"F": 1, "M": 4, "parityOK": True}, tch1_bits="0" * 144),
                                   voice(rich={"F": 1, "M": 3, "parityOK": False}, tch1_bits="0" * 144)])
def test_only_saved_confirmed_voice_allocations_enable_analysis(open_capture, frame):
    anatomy = open_capture([frame])
    show(anatomy, 0)
    assert str(anatomy.voice_button.cget("state")) == "disabled"
    anatomy._open_voice_analysis()
    assert anatomy._voice_window is None


@pytest.mark.parametrize("size", ["1040x680", "880x620"])
def test_small_research_window_keeps_controls_and_tabs_visible(open_capture, size):
    anatomy = open_capture([received_frame()])
    show(anatomy, 0)
    anatomy._open_voice_analysis()
    window = anatomy._voice_window
    window.attributes("-alpha", 0)
    window.geometry(size)
    ready(window)
    window.update()
    assert window.key_entry.winfo_ismapped() and window.blocks.winfo_ismapped()
    assert window.tabs.winfo_height() > 180
    assert all(button.winfo_rooty() + button.winfo_height() <= window.winfo_rooty() + window.winfo_height()
               for button in window.output_buttons)


def test_reading_guide_remains_available_when_analysis_is_invalid(open_capture):
    anatomy = open_capture([received_frame()])
    show(anatomy, 0)
    anatomy._open_voice_analysis()
    window = anatomy._voice_window
    window.withdraw()
    ready(window)
    window.guide_topic.set("FEC・e0/e1・品質の限界")
    window._show_guide()
    window.key_var.set("32768")
    window._request()
    assert window._result is None
    content = window.guide_text.get("1.0", "end")
    assert "failure=falseでも" in content and "キーが正しい" in content
    assert window.guide_text.cget("wrap") == "word"
    assert str(window.guide_text.cget("state")) == "disabled"
