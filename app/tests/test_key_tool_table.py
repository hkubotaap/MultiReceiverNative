# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import pytest

key_tool = pytest.importorskip("key_tool")
tk = key_tool.tk


@pytest.fixture
def root(tk_root):
    yield tk_root
    for child in tk_root.winfo_children():
        child.destroy()


def test_recording_row_reads_time_channel_and_frequency_from_name():
    row = key_tool.recording_row(r"C:\x\20261002_004914_283138_ch28_351200000_0699ef087314.t98raw", 2.64)
    assert row[:4] == ("10/02 00:49:14", "3R CH01", "351.20000", "2.6s")
    assert row[4:] == ("", "", "", "", "", "", "")   # filled in by the background pass
    sdr_sharp = key_tool.recording_row("legacy_capture.t98raw", None)
    assert sdr_sharp[0] == "legacy_capture" and sdr_sharp[1:4] == ("", "", "?")


def test_table_behaves_like_the_listbox_it_replaced(root):
    table = key_tool.RecordingTable(root)
    table.pack()
    table.insert(tk.END, *[("t", "", "", "", "", "", "", "")] * 5)
    events = []
    table.bind("<<ListboxSelect>>", lambda e: events.append(table.curselection()))
    assert table.size() == 5 and table.curselection() == ()
    table.selection_set(1, 3)
    table.activate(3)
    root.update()
    assert table.curselection() == (1, 2, 3) and table.index(tk.ACTIVE) == 3
    assert events == []                       # programmatic selection is silent, like a Listbox
    table.tree.selection_set(("4",))          # what a user click does
    root.update()
    assert events == [(4,)]
    table.selection_clear(0, tk.END)
    table.selection_set(0, tk.END)
    assert table.curselection() == (0, 1, 2, 3, 4)
    table.update_row(2, "#b42318", csm="局A (200100002)", crc="45%")
    assert table.tree.set("2", "csm") == "局A (200100002)" and table.tree.item("2", "tags") == ("#b42318",)
    assert table.nearest(-5) == -1
    table.delete(0, tk.END)
    assert table.size() == 0


def test_columns_fit_their_content_and_old_window_size_is_widened_once(root):
    table = key_tool.RecordingTable(root)
    body = key_tool.tkfont.nametofont("TkDefaultFont")
    assert int(table.tree.column("time", "width")) >= body.measure("10/02 00:49:14")
    assert table.natural_width() > sum(body.measure(sample) for _, _, sample, _ in table.COLUMNS)
    assert key_tool.KeyTool._initial_geometry({"geometry": "760x560+757+176"}) == "1240x780+757+176"
    assert key_tool.KeyTool._initial_geometry({"geometry": "1239x724+182+54", "layout_version": 2}) == "1240x780+182+54"
    assert key_tool.KeyTool._initial_geometry({"geometry": "1100x700+1+2", "layout_version": 3}) == "1100x700+1+2"
    assert key_tool.KeyTool._initial_geometry({}) == "1240x780"


def test_update_rows_writes_values_and_colour_in_one_pass(root):
    table = key_tool.RecordingTable(root)
    table.pack()
    table.insert(tk.END, *[(f"t{i}", "ch", "351.1", "5.0s", "", "", "", "", "", "", "") for i in range(4)])
    table.update_rows([(1, {"csm": "局A (200100002)", "crc": "45%", "color": "#b42318"}),
                       (3, {"uc": "0(一斉)", "color": "#217a45"}),
                       (99, {"csm": "ignored"})])                 # a row that is not there is skipped
    assert table.tree.set("1", "csm") == "局A (200100002)" and table.tree.set("1", "crc") == "45%"
    assert table.tree.item("1", "tags") == ("#b42318",) and table.tree.item("3", "tags") == ("#217a45",)
    assert table.tree.set("1", "time") == "t1" and table.tree.set("0", "csm") == ""     # others untouched
    assert not table.tree.item("0", "tags")
    # Same call again with the same values leaves the table as it is.
    before = [table.tree.item(str(i), "values") for i in range(4)]
    table.update_rows([(1, {"csm": "局A (200100002)", "crc": "45%", "color": "#b42318"})])
    assert [table.tree.item(str(i), "values") for i in range(4)] == before
