# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import os

import pytest

key_tool = pytest.importorskip("key_tool")
tk = key_tool.tk

BASE = "20261002_000016_652778_ch40_351275000_0e56e60df58b"
OTHER = "20261002_000016_652778_ch40_351275000_ffffffffffff"   # same second, different call


@pytest.fixture
def data(tmp_path, monkeypatch):
    dirs = {name: tmp_path / name for name in ("raw", "edu", "rec")}
    for name, path in dirs.items():
        (path / "2026-10-02").mkdir(parents=True)
    monkeypatch.setattr(key_tool, "RAW_DIR", str(dirs["raw"]))
    monkeypatch.setattr(key_tool, "EDU_DIR", str(dirs["edu"]))
    monkeypatch.setattr(key_tool, "REC_DIR", str(dirs["rec"]))

    def call(base):
        day = "2026-10-02"
        files = [dirs["raw"] / day / f"{base}.t98raw", dirs["edu"] / day / f"{base}.jsonl",
                 dirs["rec"] / day / f"{base}_live.wav", dirs["rec"] / day / f"{base}_enh_raw.wav"]
        for path in files:
            path.write_bytes(b"x")
        return [str(path) for path in files]

    return call


def test_recording_files_finds_companions_without_touching_other_calls(data):
    mine, other = data(BASE), data(OTHER)
    assert sorted(key_tool.recording_files(mine[0])) == sorted(mine)
    assert not set(key_tool.recording_files(mine[0])) & set(other)


def test_delete_recordings_moves_each_call_to_the_recycle_bin_and_reports_failures(data, recycle_bin):
    first, second, kept = data(BASE), data(OTHER), data("20261002_000099_000000_ch01_351200000_aaaaaaaaaaaa")
    deleted, errors = key_tool.delete_recordings([first[0], second[0]])
    assert deleted == [first[0], second[0]] and errors == []
    assert not any(os.path.exists(p) for p in first + second)
    assert sorted(recycle_bin.moved) == sorted(first + second)
    assert all(os.path.exists(p) for p in kept)

    # A raw that cannot be moved keeps its companions; already-missing raws count as deleted.
    locked = data(BASE)
    recycle_bin.locked.add(locked[0])
    deleted, errors = key_tool.delete_recordings([locked[0], second[0]])
    assert deleted == [second[0]] and [p for p, _ in errors] == [locked[0]]
    assert all(os.path.exists(p) for p in locked)


def test_gui_deletes_multiple_selected_rows_after_one_confirmation(data, monkeypatch, tk_root):
    root = tk_root
    try:
        calls = [data(f"20261002_00001{i}_000000_ch0{i}_35120000{i}_{i:012d}") for i in range(4)]
        prompts = []
        monkeypatch.setattr("tkinter.messagebox.askyesno", lambda title, text, **kw: prompts.append(text) or True)

        class Tool:
            _delete_paths = key_tool.KeyTool._delete_paths
            _delete_selected = key_tool.KeyTool._delete_selected
            _select_all_files = key_tool.KeyTool._select_all_files

            def __init__(self):
                self.files = [c[0] for c in calls]
                self.filelist = key_tool.RecordingTable(root)
                self.filelist.insert(tk.END, *[key_tool.recording_row(p, 1.0) for p in self.files])
                self.curpath = calls[1][0]
                self.stopped = self.refreshed = False
                self._enh_cache = {(calls[1][0], 1, "x"): "a.wav", (calls[0][0], 1, "x"): "b.wav"}
                self._file_gen = 0
                self._loading_path = None
                self.messages = []

            def _stop_play(self): self.stopped = True
            def _draw_spectrogram(self): pass
            def _msg(self, text): self.messages.append(text)
            def _refresh_files(self): self.refreshed = True

        tool = Tool()
        tool.filelist.selection_set(1, 2)
        tool._delete_selected()
        assert len(prompts) == 1 and "2 件の録音" in prompts[0] and "WAV 4" in prompts[0]
        assert not any(os.path.exists(p) for c in calls[1:3] for p in c)
        assert all(os.path.exists(p) for c in (calls[0], calls[3]) for p in c)
        assert tool.stopped and tool.curpath is None and tool.refreshed
        assert list(tool._enh_cache) == [(calls[0][0], 1, "x")]
        assert tool.messages == ["削除: 2 件"]
        assert tool._select_all_files() == "break" and tool.filelist.curselection() == (0, 1, 2, 3)
    finally:
        for child in root.winfo_children():
            child.destroy()
