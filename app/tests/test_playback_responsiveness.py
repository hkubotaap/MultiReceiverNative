# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Interactive playback: live gain, cancellation and work off the UI thread."""
import queue
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

key_tool = pytest.importorskip("key_tool")


def drain(tool, predicate, timeout=3):
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        try:
            tool.posted.get(timeout=.02)()
        except queue.Empty:
            pass
    assert predicate(), "background operation did not complete"


def test_manual_volume_changes_output_without_reloading_or_moving_playhead():
    player = key_tool.SeekPlayer()
    player.available = True  # Callback-only test; no audio device is opened.
    source = np.tile(np.array([30000, -30000, 1000, -1000], np.int16), 4)
    player.load(source, 8000)
    player.seek_frac(.25)
    tool = SimpleNamespace(_play=player, volvar=SimpleNamespace(get=lambda: 50),
                           _decode_gen=7, _render_pending=True,
                           _replay=lambda: pytest.fail("manual volume restarted playback"))
    before = player.position_sec()
    key_tool.KeyTool._manual_volume_changed(tool)
    assert player.position_sec() == before
    assert tool._decode_gen == 7 and tool._render_pending
    output = np.empty((4, 1), np.int16)
    player._callback(output, 4, None, None)
    np.testing.assert_array_equal(output[:, 0], source[4:8] // 2)
    tool.volvar.get = lambda: 200
    key_tool.KeyTool._manual_volume_changed(tool)
    player._callback(output, 4, None, None)
    np.testing.assert_array_equal(output[:, 0], [32767, -32768, 2000, -2000])
    tool.volvar.get = lambda: 0
    key_tool.KeyTool._manual_volume_changed(tool)
    player._callback(output, 4, None, None)
    assert not np.any(output)
    np.testing.assert_array_equal(player._pcm, source)


def test_first_output_timing_distinguishes_initial_silence_from_nonzero_audio():
    player = key_tool.SeekPlayer()
    player.available = True
    player.load(np.array([0] * 4 + [100] * 4, dtype=np.int16), 8000)
    output = np.empty((4, 1), dtype=np.int16)
    player._callback(output, 4, None, None)
    assert player.first_callback_at is not None and player.first_audio_at is None
    player._callback(output, 4, None, None)
    assert player.first_audio_at >= player.first_callback_at


def test_old_worker_cannot_append_to_or_finish_replacement_stream():
    player = key_tool.SeekPlayer()
    old_token = player.start_stream(8000, 32)
    new_token = player.start_stream(8000, 32)
    player.append(np.ones(8, np.int16), old_token)
    player.finish_stream(old_token)
    assert player._filled == 0 and player._streaming
    player.append(np.full(8, 9, np.int16), new_token)
    player.finish_stream(new_token)
    np.testing.assert_array_equal(player._pcm[:8], np.full(8, 9, np.int16))
    assert player._filled == 8 and not player._streaming


class Widget:
    def config(self, **kwargs):
        self.options = kwargs
    configure = config   # tk widgets accept both spellings
    def delete(self, *args): pass
    def pack(self, **kwargs): pass
    def pack_forget(self): pass


class LoadTool:
    _on_file = key_tool.KeyTool._on_file
    _file_loaded = key_tool.KeyTool._file_loaded
    _file_load_failed = key_tool.KeyTool._file_load_failed
    _stop_play = key_tool.KeyTool._stop_play
    _replay_loaded = key_tool.KeyTool._replay_loaded
    _audio_playing = key_tool.KeyTool._audio_playing
    _resolve_recording_key = staticmethod(key_tool.KeyTool._resolve_recording_key)
    _csm_segments_for = key_tool.KeyTool._csm_segments_for
    _csm_suspects_for = key_tool.KeyTool._csm_suspects_for

    def __init__(self):
        self.files = ["old.t98raw", "new.t98raw"]
        self.selected = 0
        self.filelist = SimpleNamespace(curselection=lambda: (self.selected,), index=lambda _: self.selected)
        self.posted = queue.Queue()
        self.messages, self.played = [], []
        self._file_gen = self._decode_gen = 0
        self._loading_path = self.curpath = self.frames = self._play = None
        self._load_autoplay = False
        self._load_play_request = None
        self._render_pending = False
        self.alias = {}
        self.info, self.candlist, self.restore_btn, self.playbtn, self.plain_btn = [Widget() for _ in range(5)]
        self.keyvar = SimpleNamespace(set=lambda value: setattr(self, "key", value))

    def _post(self, fn): self.posted.put(fn)
    def _msg(self, message, flush=True): self.messages.append(message)
    def _draw_spectrogram(self): pass
    def _draw_playhead(self): pass
    def _update_time(self): pass
    def _refresh_files(self): pass
    def _edu_summary(self, path): return None
    def _edu_crc_summary(self, path): return "CRCなし"
    def _user_maker_text(self, path): return "ユーザなし"
    def _data_comm_note(self, path): return ""
    def _autoplay_loaded(self): self.played.append(self.curpath)
    def _play_key(self, key, start_frac=None):
        if self._loading_path:
            return key_tool.KeyTool._play_key(self, key, start_frac)
        self.played.append((self.curpath, key, start_frac))


def test_file_loading_returns_immediately_and_switch_discards_old_result(monkeypatch):
    tool = LoadTool()
    entered, release = threading.Event(), threading.Event()
    main_thread = threading.get_ident()
    def read(path):
        assert threading.get_ident() != main_thread
        if path == tool.files[0]:
            entered.set()
            assert release.wait(3)
        return 351200000, [[bytes(9)] * 4], path, False
    monkeypatch.setattr(key_tool, "read_raw", read)
    try:
        tool._on_file(None, autoplay=True)
        assert entered.wait(1)  # UI call has returned while file I/O is blocked.
        assert tool.frames is None
        tool.selected = 1
        tool._on_file(None, autoplay=True)
        drain(tool, lambda: tool.frames is not None)
        assert tool.curpath == "new.t98raw" and tool.csm == "new.t98raw"
        assert tool.played == ["new.t98raw"]
    finally:
        release.set()


def test_double_click_plays_the_loaded_recording_without_reloading_unless_it_grew(tmp_path, monkeypatch):
    # The first click of a double click loads the recording; the second must not clear
    # and redraw the right-hand side by loading it again.
    path = tmp_path / "20261020_120000_rec.t98raw"
    path.write_bytes(bytes(100))
    tool = LoadTool()
    tool.files = [str(path)]
    reads = []
    def read(p):
        reads.append(p)
        return 351200000, [[bytes(9)] * 4], "123", False
    monkeypatch.setattr(key_tool, "read_raw", read)
    tool._on_file(None)
    drain(tool, lambda: tool.frames is not None)
    tool.info.options = None
    tool._on_file(None, autoplay=True)
    assert len(reads) == 1 and tool.info.options is None
    assert tool.played == [str(path)]
    path.write_bytes(bytes(200))        # still recording: frames were appended → load again
    tool._on_file(None, autoplay=True)
    drain(tool, lambda: len(reads) == 2 and tool.frames is not None and tool._loading_path is None)
    assert tool.played == [str(path), str(path)]


@pytest.mark.parametrize("stop", [True, False])
def test_stop_during_load_cancels_autoplay_and_explicit_play_is_deferred(monkeypatch, stop):
    tool = LoadTool()
    entered, release = threading.Event(), threading.Event()
    def summary(path):
        entered.set()
        assert release.wait(3)
        return None
    tool._edu_summary = summary
    monkeypatch.setattr(key_tool, "read_raw", lambda _: (351200000, [[bytes(9)] * 4], "123", False))
    try:
        tool._on_file(None, autoplay=True)
        assert entered.wait(1)
        tool._play_key(123, .5)
        assert not tool.played
        if stop:
            tool._stop_play()
        release.set()
        drain(tool, lambda: tool.frames is not None)
        assert tool.played == ([] if stop else [("old.t98raw", 123, .5)])
    finally:
        release.set()


def test_spectrogram_calculation_runs_in_background_and_discards_stale_image(monkeypatch):
    entered, release = threading.Event(), threading.Event()
    main_thread = threading.get_ident()
    shown = []
    tool = SimpleNamespace(_spec_gen=0, _spec_lock=threading.Lock(), _play_pcm=np.zeros(640, np.int16),
                           _play_rate=8000, posted=queue.Queue(), _draw_playhead=lambda: None)
    tool.seek = SimpleNamespace(winfo_width=lambda: 600, winfo_height=lambda: 80,
                                delete=lambda *args: None,
                                create_image=lambda *args, **kwargs: shown.append(kwargs["image"]))
    def image(pcm, *args):
        assert threading.get_ident() != main_thread
        value = int(pcm[0])
        if not value:
            entered.set()
            assert release.wait(3)
        return value
    tool._spectrogram_image = image
    tool._post = tool.posted.put
    tool._show_spectrogram = lambda gen, im: key_tool.KeyTool._show_spectrogram(tool, gen, im)
    import PIL.ImageTk
    def photo(im, **kwargs):
        assert threading.get_ident() == main_thread
        return im
    monkeypatch.setattr(PIL.ImageTk, "PhotoImage", photo)
    try:
        key_tool.KeyTool._draw_spectrogram(tool)
        assert entered.wait(1)
        tool._play_pcm = np.ones(640, np.int16)
        key_tool.KeyTool._draw_spectrogram(tool)
        release.set()
        drain(tool, lambda: bool(shown))
        assert shown == [1]
    finally:
        release.set()


def test_real_tk_load_autoplay_and_volume_slider_keep_playback_position(tmp_path):
    # Isolate Tk and settings in a subprocess, using the real C decoder and a
    # silent audio stream. This exercises the actual widget command bindings.
    script = r'''
import json, threading, time
import numpy as np
import key_tool
main_thread = threading.get_ident()
entered, release = threading.Event(), threading.Event()
def read(path):
    assert threading.get_ident() != main_thread
    entered.set()
    assert release.wait(5)
    return 351200000, [[bytes(9)] * 4 for _ in range(60)], "123", False
class Stream:
    samplerate = 8000
    starts = 0
    def start(self): self.starts += 1
    def stop(self): pass
    def close(self): pass
class SilentPlayer(key_tool.SeekPlayer):
    def __init__(self):
        super().__init__()
        self.available = True
    def _ensure_stream(self):
        if self._stream is None:
            self._stream = Stream()
key_tool.SeekPlayer = SilentPlayer
key_tool.read_raw = read
key_tool.KeyTool._refresh_files = lambda self: None
key_tool.KeyTool._prewarm = staticmethod(lambda: None)
key_tool.KeyTool._prewarm_vf = staticmethod(lambda: None)
tool = key_tool.KeyTool()
tool.withdraw()
tool.files = ["sample.t98raw"]
tool.filelist.insert(key_tool.tk.END, key_tool.recording_row(tool.files[0], 4.8))
tool.filelist.selection_set(0)
tool.filelist.activate(0)
def pump_until(predicate):
    deadline = time.monotonic() + 10
    while not predicate() and time.monotonic() < deadline:
        tool.update()
        time.sleep(.003)
    assert predicate()
try:
    tool._on_file(None, autoplay=True)
    assert entered.wait(1)
    tool.update()  # remains responsive while the read is blocked
    assert tool.frames is None
    release.set()
    pump_until(lambda: tool._cur_play is not None)
    assert tool._play.playing
    assert tool._play._stream.starts == 1
    tool._play._callback(np.empty((320, 1), np.int16), 320, None, None)
    position, generation = tool._play.position_sec(), tool._decode_gen
    tool.volvar.set(50)
    pump_until(lambda: tool._play._volume == .5)
    assert tool._play.position_sec() == position
    assert tool._decode_gen == generation
    assert tool._play._stream.starts == 1
    tool._stop_play()
    tool.update()
    assert not tool._play.playing
    print("RESULT" + json.dumps({"position": position, "volume": tool._play._volume}))
finally:
    release.set()
    tool._on_close()
'''
    app = Path(key_tool.__file__).parent
    env = dict(os.environ, STD_T98_DATA_DIR=str(tmp_path), PYTHONIOENCODING="utf-8")
    result = subprocess.run([sys.executable, "-B", "-c", script], cwd=app, env=env,
                            capture_output=True, text=True, encoding="utf-8", timeout=40)
    assert result.returncode == 0, result.stdout + result.stderr
    line = next((s for s in result.stdout.splitlines() if s.startswith("RESULT")), None)
    assert line, result.stdout + result.stderr
    assert json.loads(line[6:]) == {"position": .04, "volume": .5}


class PlayingPlayer:
    available = True

    def __init__(self):
        self.playing = True
        self.stopped = 0

    def stop(self):
        self.stopped += 1
        self.playing = False


def test_clicking_another_recording_keeps_the_audio_but_a_double_click_switches(monkeypatch):
    tool = LoadTool()
    monkeypatch.setattr(key_tool, "read_raw", lambda _: (351200000, [[bytes(9)] * 4], "123", False))
    tool._play, tool._play_pcm, tool._play_src = PlayingPlayer(), np.zeros(8000, np.int16), "old.t98raw"
    tool.curpath = "old.t98raw"
    tool.selected = 1
    decode_gen = tool._decode_gen
    tool._on_file(None)                                   # a single click while it plays
    assert tool._play.playing and tool._play.stopped == 0 and tool._decode_gen == decode_gen
    assert tool._play_pcm is not None and tool.curpath == "new.t98raw"   # info shows the selection
    drain(tool, lambda: tool.frames is not None)
    tool.selected = 0
    tool._on_file(None, autoplay=True)                    # a double click plays the other one
    assert tool._play.stopped == 1 and tool._decode_gen == decode_gen + 1


def test_a_finished_playback_does_not_become_the_selected_recordings_audio():
    finished = SimpleNamespace(_decode_gen=3, _play_src="old.t98raw", curpath="new.t98raw",
                               _cur_raw_pcm=None, _cur_pcm=None, _cur_play=None, _cur_quality=None, _cur_key=0,
                               _render_pending=True, _draw_spectrogram=lambda: None, _msg=lambda *a, **k: None)
    finished._playing_selected = lambda: key_tool.KeyTool._playing_selected(finished)
    key_tool.KeyTool._finish_progressive(finished, 3, 7, np.ones(80, np.int16), None, "鍵7",
                                         completed_pcm=np.ones(80, np.int16), voice_stats=(1, 0.5))
    assert finished._cur_pcm is None and finished._cur_key == 0 and not finished._render_pending
