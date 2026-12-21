# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import time
import tkinter as tk

import numpy as np
import pytest

from codec_compare_window import CodecCompareWindow
from test_ambe_voice_analysis import burst, encrypted_burst
from test_ambe_voice_window import FakePlayer


@pytest.fixture(autouse=True)
def compare_preferences(monkeypatch, tmp_path):
    path = tmp_path / 'codec_compare.json'
    monkeypatch.setattr('core.ui.codec_compare_settings.DEFAULT_PATH', path)
    return path


def ready(window):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        window.update()
        if window._result is not None:
            return window._result
        time.sleep(.01)
    pytest.fail(window.status.cget("text"))


def test_compare_audition_key_invalidation_and_export(tk_root, monkeypatch, tmp_path):
    key = tk.StringVar(tk_root, "123")
    window = CodecCompareWindow(tk_root, bursts=[encrypted_burst(123)], key_var=key, player_factory=FakePlayer)
    window.withdraw()
    try:
        for name, var in window.codec_vars.items():
            var.set(name in ("independent-c", "mbelib"))
        window.repeats_var.set("1")
        window._request()
        result = ready(window)
        assert result["summary"]["key"] == 123
        assert len(window.table.get_children()) == 2
        window._play()
        assert window._player.playing and window._player.rate == 8000
        from core.analysis.codec_quality import apply_listening_gain
        row = result['codecs'][0]
        gain = result['audition_level_matching']['gains'][row['id']]
        np.testing.assert_array_equal(window._player.pcm, apply_listening_gain(row['pcm'], gain))
        monkeypatch.setattr("codec_compare_window.filedialog.askdirectory", lambda **_kw: str(tmp_path))
        window._export()
        assert len(list(tmp_path.glob("ambe_compare_*/comparison.json"))) == 1
        old = window._generation
        key.set("42")
        assert window._result is None and not window._player.playing
        window._queue.put((old, "done", result))
        window.after_cancel(window._poll)
        window._poll_result()
        assert window._result is None
        assert "disabled" in window.play_button.state()
    finally:
        window.destroy()


def test_invalid_key_no_selection_cancel_and_close_are_safe(tk_root):
    window = CodecCompareWindow(tk_root, bursts=[burst()])
    window.withdraw()
    window.key_var.set("bad")
    window._request()
    assert "0〜32767" in window.status.cget("text")
    window.key_var.set("0")
    for var in window.codec_vars.values():
        var.set(False)
    window._request()
    assert "選んで" in window.status.cget("text")
    window._cancel_work()
    assert window._cancel.is_set()
    window.destroy()
    window.destroy()


@pytest.mark.parametrize("geometry", ["1120x740", "900x640"])
def test_playback_and_export_fit_at_supported_window_sizes(tk_root, geometry):
    window = CodecCompareWindow(tk_root, bursts=[burst()])
    try:
        window.geometry(geometry)
        window.update()
        assert window.table.winfo_height() >= 60
        for button in (window.play_button, window.export_button):
            assert button.winfo_ismapped()
            assert button.winfo_rooty() + button.winfo_height() <= window.winfo_rooty() + window.winfo_height()
            assert button.winfo_rootx() + button.winfo_width() <= window.winfo_rootx() + window.winfo_width()
        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)
        checks = [widget for widget in descendants(window) if widget.winfo_class() == 'TCheckbutton']
        assert any(widget.cget('text').startswith('NCD-Stream') for widget in checks)
        assert any(widget.cget('text') == 'NCD-LUT v2 (学習コードブック・C/CPU)' for widget in checks)
        for check in checks:
            assert check.winfo_ismapped()
            assert check.winfo_rootx() + check.winfo_width() <= window.winfo_rootx() + window.winfo_width()
    finally:
        window.destroy()


def test_shared_integer_key_rejects_invalid_paste_and_handles_empty_text(tk_root):
    key = tk.IntVar(tk_root, 0)
    window = CodecCompareWindow(tk_root, bursts=[burst()], key_var=key)
    window.withdraw()
    try:
        window.key_entry.delete(0, "end")
        for invalid in ("abc", "-1", "32768", "１２３"):
            window.key_entry.insert(0, invalid)
            assert window.key_entry.get() == ""
        window._request()
        assert "0〜32767" in window.status.cget("text")
        assert window._result is None
        window.key_entry.insert(0, "42")
        assert key.get() == 42
    finally:
        window.destroy()


class VolumePlayer(FakePlayer):
    volume = 1.0
    def set_volume(self, volume):
        self.volume = volume


def test_audition_volume_is_0_to_400_percent_and_applies_while_playing(tk_root):
    window = CodecCompareWindow(tk_root, bursts=[burst()], player_factory=VolumePlayer)
    window.withdraw()
    try:
        assert window.volume_var.get() == 100
        window._play_pcm(np.ones(160, np.int16))
        assert window._player.playing and window._player.volume == 1.0
        window.volume_var.set(250)                      # live, without reloading the PCM
        assert window._player.volume == 2.5
        window.volume_var.set(900)                      # clamped to the slider range
        assert window._player.volume == 4.0
    finally:
        window.destroy()


def test_seek_player_accepts_up_to_four_times():
    from key_tool import SeekPlayer
    player = SeekPlayer()
    player.set_volume(3.5)
    assert player._volume == 3.5
    player.set_volume(9)
    assert player._volume == 4.0


def test_repeat_count_is_saved_on_close_and_restored(tk_root, compare_preferences):
    window = CodecCompareWindow(tk_root, bursts=[burst()])
    assert window.repeats_var.get() == "3"
    window.repeats_var.set("6")
    window.destroy()
    window = CodecCompareWindow(tk_root, bursts=[burst()])
    try:
        assert window.repeats_var.get() == "6"
        window.repeats_var.set("99")              # invalid: the saved value stays
    finally:
        window.destroy()
    window = CodecCompareWindow(tk_root, bursts=[burst()])
    try:
        assert window.repeats_var.get() == "6"
    finally:
        window.destroy()


def test_repeat_count_is_saved_when_the_application_closes(tk_root, compare_preferences):
    root = tk.Toplevel(tk_root)
    window = CodecCompareWindow(root, bursts=[burst()])
    window.repeats_var.set("8")
    root.destroy()                                # closing the parent destroys the comparison window
    window = CodecCompareWindow(tk_root, bursts=[burst()])
    try:
        assert window.repeats_var.get() == "8"
    finally:
        window.destroy()


def test_codec_and_soft_fec_checkboxes_survive_reopening(tk_root, compare_preferences):
    window = CodecCompareWindow(tk_root, bursts=[burst()])
    available = set(window._available_codecs)
    expected = {name: name in ('independent-python', 'ncd-stream', 'ncd-lut') for name in available}
    try:
        for name, value in expected.items():
            window.codec_vars[name].set(value)
        window.soft_var.set(True)
        assert compare_preferences.is_file()  # saved when toggled, before the window closes
    finally:
        window.destroy()
    window = CodecCompareWindow(tk_root, bursts=[burst()])
    try:
        assert {name: window.codec_vars[name].get() for name in available} == expected
        assert window.soft_var.get() is True
    finally:
        window.destroy()


def test_all_unchecked_is_preserved_and_unavailable_choice_is_not_overwritten(tk_root, monkeypatch, compare_preferences):
    import json
    from codec_compare_window import codec_status
    rows = codec_status()
    real = next(row for row in rows if row['id'] == 'ncd-stream')
    compare_preferences.write_text(json.dumps({'codecs': {r['id']: False for r in rows} | {'ncd-stream': True}}))
    monkeypatch.setattr('codec_compare_window.codec_status', lambda: [
        {**row, 'available': False} if row['id'] == 'ncd-stream' else row for row in rows])
    window = CodecCompareWindow(tk_root, bursts=[burst()])
    try:
        assert not any(var.get() for var in window.codec_vars.values())
        window.soft_var.set(True)
    finally:
        window.destroy()
    assert json.loads(compare_preferences.read_text())['codecs']['ncd-stream'] is True
    if real['available']:
        monkeypatch.setattr('codec_compare_window.codec_status', lambda: rows)
        window = CodecCompareWindow(tk_root, bursts=[burst()])
        try:
            assert window.codec_vars['ncd-stream'].get()
        finally:
            window.destroy()


def test_comparison_prewarm_respects_saved_unchecked_choices(tk_root, monkeypatch, compare_preferences):
    import json
    compare_preferences.write_text(json.dumps({'codecs': {'neural-gpu': False, 'ncd-stream': False, 'ncd-lut': False}}))
    monkeypatch.setenv('DCR_NEURAL_PREWARM', '1')
    monkeypatch.setattr('core.analysis.neural_vocoder.shared_worker', lambda: pytest.fail('unchecked GPU prewarmed'))
    monkeypatch.setattr('core.analysis.ncd_stream.shared_worker', lambda: pytest.fail('unchecked NCD prewarmed'))
    monkeypatch.setattr('core.analysis.ncd_lut.shared_worker', lambda: pytest.fail('unchecked LUT prewarmed'))
    window = CodecCompareWindow(tk_root, bursts=[burst()])
    window.destroy()


def test_regular_audition_levels_match_and_toggle_is_saved_without_redecoding(tk_root, compare_preferences, monkeypatch, tmp_path):
    import hashlib
    import json
    import wave
    from core.analysis.codec_comparison import compare, signal_metrics
    result = compare([burst()], ['independent-c', 'independent-python'])
    original = np.tile(np.array([-6000, -3000, 3000, 6000], np.int16), 160)
    for row, divisor in zip(result['codecs'], (1, 4)):
        row['pcm'] = original // divisor
        row['metrics'] = signal_metrics(row['pcm'])
        row['pcm_sha256'] = hashlib.sha256(row['pcm'].astype('<i2').tobytes()).hexdigest()
    source = [row['pcm'].copy() for row in result['codecs']]
    window = CodecCompareWindow(tk_root, bursts=[burst()], player_factory=VolumePlayer)
    window.withdraw()
    try:
        assert window.match_volume_var.get() is True
        window._show_result(result)
        played = []
        for row in result['codecs']:
            window.table.selection_set(row['id'])
            window._play()
            played.append(window._player.pcm.copy())
        np.testing.assert_array_equal(played[0], played[1])
        a, b = [float(window.table.set(row['id'], 'gain')) for row in result['codecs']]
        assert b-a == pytest.approx(12.0, abs=.1)
        window.match_volume_var.set(False)
        assert window._result is result and len(window.table.get_children()) == 2
        assert not window._player.playing
        window._play()
        np.testing.assert_array_equal(window._player.pcm, source[1])
        assert json.loads(compare_preferences.read_text())['match_volume'] is False
        window.match_volume_var.set(True)
        monkeypatch.setattr('codec_compare_window.filedialog.askdirectory', lambda **_: str(tmp_path))
        window._export()
        report_path = next(tmp_path.glob('ambe_compare_*/comparison.json'))
        report = json.loads(report_path.read_text(encoding='utf-8'))
        assert report['audition_level_matching']['enabled'] is True
        for index, row in enumerate(report['codecs']):
            with wave.open(str(report_path.parent / row['wav']), 'rb') as stream:
                np.testing.assert_array_equal(np.frombuffer(stream.readframes(640), '<i2'), source[index])
            with wave.open(str(report_path.parent / row['audition_wav']), 'rb') as stream:
                np.testing.assert_array_equal(np.frombuffer(stream.readframes(640), '<i2'), played[index])
            np.testing.assert_array_equal(result['codecs'][index]['pcm'], source[index])
        window.match_volume_var.set(False)
    finally:
        window.destroy()
    reopened = CodecCompareWindow(tk_root, bursts=[burst()])
    try:
        assert reopened.match_volume_var.get() is False
    finally:
        reopened.destroy()


def test_new_catalog_entry_without_custom_note_builds_all_controls(tk_root, monkeypatch):
    from core.analysis.codec_comparison import BY_ID
    entry = BY_ID["koeori-c"]
    monkeypatch.setattr("codec_compare_window.codec_status", lambda: [dict(
        id=entry.id, label=entry.label, note=entry.note, available=True,
        default_selected=False, provenance={})])
    monkeypatch.setenv("DCR_NEURAL_PREWARM", "0")
    window = CodecCompareWindow(tk_root, bursts=[burst()])
    try:
        window.withdraw()
        assert entry.id in window.codec_vars
        assert window.table.winfo_exists()
        assert window.play_button.winfo_exists()
        assert window.export_button.winfo_exists()
        assert window.listening_button.winfo_exists()
        assert window.status.winfo_exists()
    finally:
        window.destroy()
