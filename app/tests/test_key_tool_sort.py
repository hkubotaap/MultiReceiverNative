# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import time

import pytest

key_tool = pytest.importorskip("key_tool")
tk = key_tool.tk


def name(stamp, ch, freq, uid):
    return f"C:/d/raw/2026-10-02/20261002_{stamp}_000000_ch{ch:02d}_{freq}_{uid:012d}.t98raw"


A = name("010000", 40, 351275000, 1)   # 3R CH13
B = name("020000", 13, 351106250, 2)   # 3U CH06
C = name("030000", 70, 351631250, 3)   # 3T CH70
D = name("040000", 1, 351031250, 4)    # 3T CH71


def test_sort_files_puts_unknown_last_and_keeps_newest_first_on_ties():
    values = {A: 5, B: None, C: 5, D: 1}
    assert key_tool.sort_files([A, B, C, D], values.get, False) == [D, C, A, B]
    assert key_tool.sort_files([A, B, C, D], values.get, True) == [C, A, D, B]


def test_channel_sort_follows_group_then_number():
    freqs = {A: 351275000, B: 351106250, C: 351631250, D: 351031250}
    order = key_tool.sort_files(list(freqs), lambda p: key_tool.channel_sort_key(freqs[p]), False)
    assert order == [A, C, D, B]   # 3R CH13, 3T CH70, 3T CH71, 3U CH06
    assert key_tool.channel_sort_key(400_000_000) > key_tool.channel_sort_key(351_031_250)


class Tool:
    """KeyTool's sorting methods on a real RecordingTable, with file metadata stubbed."""
    _on_sort = key_tool.KeyTool._on_sort
    _show_sorted = key_tool.KeyTool._show_sorted
    _show_files = key_tool.KeyTool._show_files
    _sort_value = key_tool.KeyTool._sort_value
    _save_index = key_tool.KeyTool._save_index

    def __init__(self, root, files):
        self.filelist = key_tool.RecordingTable(root, on_sort=self._on_sort)
        self.filterlabel = tk.Label(root)
        self.files = []
        self._sort = ("time", True)
        self._sort_gen = 0
        self.alias = {"200000002": "Bravo"}
        self.posted = []
        self.meta = {A: (1.0, "200000001", 26, 1, 40.0), B: (3.0, "200000002", 7, 0, 90.0),
                     C: (2.0, None, None, None, None), D: (4.0, "200000003", 12, 1, 70.0)}
        self._show_files(files)

    def _raw_duration(self, p): return self.meta[p][0]
    def _header_cached(self, p): return (None, self.meta[p][1])
    def _edu_user_maker(self, p): return (self.meta[p][2], None)
    def _file_field(self, p, field): return {1: True, 0: False}.get(self.meta[p][3])
    def _edu_crc_pct(self, p): return self.meta[p][4]
    def _filter_summary(self): return "なし"
    def _update_filter_label(self): pass
    def _start_coloring(self): pass
    def _post(self, fn): self.posted.append(fn)

    def drain(self, timeout=5):
        deadline = time.monotonic() + timeout
        while not self.posted and time.monotonic() < deadline:
            time.sleep(0.01)
        while self.posted:
            self.posted.pop(0)()


def test_heading_clicks_sort_each_column_and_keep_selection(tk_root):
    tool = Tool(tk_root, [D, C, B, A])
    try:
        tool.filelist.selection_set(2)                       # B selected
        tool._on_sort("dur")                                  # quick column, longest first
        assert tool.files == [D, B, C, A]
        assert tool.filelist.tree.heading("dur", "text") == "長さ ▼"
        assert tool.filelist.selected_paths(tool.files) == [B]
        tool._on_sort("dur")                                  # same column flips
        assert tool.files == [A, C, B, D] and tool.filelist.tree.heading("dur", "text") == "長さ ▲"
        tool._on_sort("crc")                                  # detail column: background sort
        assert "並べ替え中" in tool.filterlabel.cget("text")
        tool.drain()
        assert tool.files == [B, D, A, C]                     # 90, 70, 40, unknown last
        assert tool.filelist.selected_paths(tool.files) == [B]
        assert tool.filelist.tree.heading("crc", "text") == "SACCH CRC ▼" and tool.filelist.tree.heading("dur", "text") == "長さ"
        tool._on_sort("csm"); tool.drain()                    # alias "Bravo" replaces B's CSM; digits sort before letters
        assert tool.files == [A, D, B, C]
        tool._on_sort("uc"); tool.drain()
        assert tool.files == [B, D, A, C]
        tool._on_sort("secret"); tool.drain()                 # 平文 before 秘話, unknown last
        assert tool.files[0] == B and tool.files[-1] == C
        tool._on_sort("ch")
        assert tool.files == [A, C, D, B]
        tool._on_sort("time")
        assert tool.files == [D, C, B, A]
    finally:
        tool.filelist.destroy(); tool.filterlabel.destroy()


def test_stale_background_sort_is_discarded(tk_root):
    tool = Tool(tk_root, [D, C, B, A])
    try:
        tool._on_sort("crc")
        tool._on_sort("time")       # a newer sort finishes first
        tool.drain()
        assert tool.files == [D, C, B, A]
    finally:
        tool.filelist.destroy(); tool.filterlabel.destroy()
