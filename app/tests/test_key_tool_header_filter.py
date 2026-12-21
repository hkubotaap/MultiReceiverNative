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


def name(stamp, freq, uid):
    return f"C:/d/raw/2026-10-02/20261002_{stamp}_000000_ch01_{freq}_{uid:012d}.t98raw"


A = name("010000", 351275000, 1)   # 3R CH13
B = name("020000", 351275000, 2)   # 3R CH13
C = name("030000", 351106250, 3)   # 3U CH06


class Tool:
    """KeyTool's header-filter methods on a real RecordingTable, file metadata stubbed."""
    for _name in ("_header_menu", "_column_values", "_value_label", "_filtered_columns", "_set_field_filter",
                  "_set_dur_filter", "_set_level_filter", "_set_crc_filter", "_clear_column_filter", "_add_filter", "_clear_filters",
                  "_update_filter_label", "_filter_summary", "_filter_conditions", "_fval_text", "_user_label",
                  "_column_menu", "_toggle_column", "_set_columns"):
        locals()[_name] = getattr(key_tool.KeyTool, _name)
    _COLUMN_FIELD = key_tool.KeyTool._COLUMN_FIELD
    _COLUMN_TITLE = key_tool.KeyTool._COLUMN_TITLE
    _FIELD_LABEL = key_tool.KeyTool._FIELD_LABEL
    DUR_PRESETS = key_tool.KeyTool.DUR_PRESETS
    CRC_PRESETS = key_tool.KeyTool.CRC_PRESETS
    LEVEL_PRESETS = key_tool.KeyTool.LEVEL_PRESETS
    MAX_MENU_VALUES = key_tool.KeyTool.MAX_MENU_VALUES

    def __init__(self, root):
        self.root = root
        self.filelist = key_tool.RecordingTable(root)
        self.filterlabel = tk.Label(root)
        self.hidelowvar = tk.BooleanVar(root, value=False)
        self.qminvar = tk.IntVar(root, value=60)
        self.files = [C, B, A]
        self._filters, self._dur_filter, self._time_filter = {}, None, None
        self.alias = {"200000002": "Bravo"}
        self.user_alias, self.makers = {}, {}
        self.refreshes = 0
        self._cfg = {}
        self.meta = {A: {"freq": 351275000, "csm": "200000001", "user": 26, "secret": True},
                     B: {"freq": 351275000, "csm": "200000002", "user": 0, "secret": False},
                     C: {"freq": 351106250, "csm": "", "user": None, "secret": None}}

    # Stand-ins for the parts of KeyTool these methods call.
    def _file_field(self, path, field): return self.meta[path][field]
    def _available_dates(self): return ["2026-10-02", "2026-10-01"]
    def _open_filter_dialog(self): self.dialog = True
    def _refresh_date_list(self): pass
    def _refresh_files(self):
        self.refreshes += 1
        self._update_filter_label()


def labels(menu):
    return [menu.entrycget(i, "label") for i in range(menu.index("end") + 1)
            if menu.type(i) != "separator"]


def invoke(menu, text, sub=None):
    for i in range(menu.index("end") + 1):
        if menu.type(i) != "separator" and menu.entrycget(i, "label").strip().startswith(text):
            if sub is None:
                return menu.invoke(i)
            return invoke(menu.nametowidget(menu.entrycget(i, "menu")), sub)
    raise AssertionError(f"{text!r} not in {labels(menu)}")


@pytest.fixture
def tool(tk_root, monkeypatch):
    menu_class = tk.Menu   # key_tool.tk is tkinter itself: keep the real class before patching
    # The stub Tool is not a widget; parent its menus to the shared root instead.
    monkeypatch.setattr(key_tool.tk, "Menu", lambda master=None, **kw: menu_class(
        master if isinstance(master, tk.Misc) else tk_root, **kw))
    t = Tool(tk_root)
    yield t
    t.filelist.destroy(); t.filterlabel.destroy()


def test_heading_right_click_is_detected_only_on_the_heading_row(tk_root):
    window = tk.Toplevel(tk_root)
    try:
        table = key_tool.RecordingTable(window)
        table.pack(fill=tk.BOTH, expand=True)
        table.insert(tk.END, key_tool.recording_row(A, 1.0))
        window.geometry("1200x200")
        window.update()
        x_crc = sum(int(table.tree.column(k, "width")) for k in table.KEYS[:table.KEYS.index("crc")]) + 10
        x_level = sum(int(table.tree.column(k, "width")) for k in table.KEYS[:-1]) + 10
        assert table.heading_at(5, 5) == "time"
        assert table.heading_at(x_crc, 5) == "crc"
        assert table.heading_at(x_level, 5) == "level"
        assert table.heading_at(5, 40) is None            # a row, not the heading
    finally:
        window.destroy()


def test_value_columns_list_values_with_counts_and_apply_filters(tool):
    menu = tool._header_menu("ch")
    entries = labels(menu)
    assert entries[0] == "「ch」で絞り込み  (表示中 3 件)"
    assert "3R CH13  351.27500MHz  (2)" in [e.strip() for e in entries]
    assert "3U CH06  351.10625MHz  (1)" in [e.strip() for e in entries]
    invoke(menu, "3R CH13", sub="これだけ表示")
    assert tool._filters == {"freq": ("inc", {351275000})} and tool.refreshes == 1
    assert tool.filelist.tree.heading("ch", "text").endswith("*")
    assert tool.filelist.tree.heading("freq", "text").endswith("*")
    freq_entries = labels(tool._header_menu("freq"))                # listed in frequency order
    assert "✓ 351.27500MHz  3R CH13  (2)" in freq_entries and "   351.10625MHz  3U CH06  (1)" in freq_entries

    invoke(tool._header_menu("csm"), "Bravo (200000002)", sub="含まない に追加")
    assert tool._filters["csm"] == ("exc", {"200000002"})
    assert any(e.startswith("✕ Bravo") for e in labels(tool._header_menu("csm")))
    assert "(CSM なし)  (1)" in [e.strip() for e in labels(tool._header_menu("csm"))]

    invoke(tool._header_menu("uc"), "0(一斉)", sub="含む に追加")
    assert tool._filters["user"] == ("inc", {0})
    invoke(tool._header_menu("secret"), "秘話", sub="これだけ表示")
    assert tool._filters["secret"] == ("inc", {True})

    invoke(tool._header_menu("csm"), "この項目の絞り込みを解除")
    assert "csm" not in tool._filters
    assert not tool.filelist.tree.heading("csm", "text").endswith("*")


def test_date_length_and_crc_columns_use_presets(tool):
    invoke(tool._header_menu("time"), "2026-10-01")
    assert tool._filters["date"] == ("inc", {"20261001"})
    assert any(e.startswith("✓ 2026-10-01") for e in labels(tool._header_menu("time")))
    invoke(tool._header_menu("time"), "日時の範囲を指定...")
    assert tool.dialog

    invoke(tool._header_menu("dur"), "5 秒以上")
    assert tool._dur_filter == (">=", 5.0)
    assert any(e.startswith("✓ 5 秒以上") for e in labels(tool._header_menu("dur")))

    invoke(tool._header_menu("crc"), "CRC 70% 未満を隠す")
    assert tool.hidelowvar.get() and tool.qminvar.get() == 70
    assert "CRC≥70%" in tool.filterlabel.cget("text")
    assert tool._filtered_columns() == {"time", "dur", "crc"}

    for column in ("time", "dur", "crc"):
        invoke(tool._header_menu(column), "この項目の絞り込みを解除")
    assert tool._filtered_columns() == set() and "date" not in tool._filters
    clear = tool._header_menu("dur")
    index = next(i for i in range(clear.index("end") + 1)
                 if clear.type(i) != "separator" and clear.entrycget(i, "label") == "この項目の絞り込みを解除")
    assert clear.entrycget(index, "state") == "disabled"


def test_level_column_menu_offers_sorting_weakest_first(tool):
    entries = [e.strip() for e in labels(tool._header_menu("level"))]
    assert entries[0].startswith("「受信レベル」で絞り込み")
    assert "弱い順に並べ替え" in entries


def test_level_column_presets_filter_at_least_or_at_most(tool):
    menu = tool._header_menu("level")
    entries = [e.strip() for e in labels(menu)]
    assert "+10 dB 以上" in entries and "+3 dB 以下" in entries
    index = next(i for i in range(menu.index("end") + 1)
                 if menu.type(i) != "separator" and menu.entrycget(i, "label").strip() == "+10 dB 以上")
    menu.invoke(index)
    assert tool._level_filter == (10, None, False) and "level" in tool._filtered_columns()
    assert "✓ +10 dB 以上" in labels(tool._header_menu("level"))
    tool._clear_column_filter("level")
    assert tool._level_filter is None


def test_secret_column_clears_both_flag_and_privacy_type_filters(tool):
    tool._filters = {"secret": ("inc", {True}), "secret_type": ("inc", {"強化秘話"}),
                     "user": ("inc", {26})}
    assert "secret" in tool._filtered_columns()
    invoke(tool._header_menu("secret"), "この項目の絞り込みを解除")
    assert tool._filters == {"user": ("inc", {26})}
    assert "secret" not in tool._filtered_columns()



def test_columns_can_be_hidden_and_shown_from_the_heading_menu(tool, tk_root):
    menu = tool._header_menu("ch")
    assert "表示する項目" in [e.strip() for e in labels(menu)]
    sub = menu.nametowidget(menu.entrycget(menu.index("表示する項目"), "menu"))
    assert [sub.entrycget(i, "label") for i in range(len(key_tool.RecordingTable.COLUMNS))] ==         [title for _k, title, _s, _a in key_tool.RecordingTable.COLUMNS]
    tool._toggle_column("freq")
    tool._toggle_column("gap")
    shown = tool.filelist.visible_columns()
    assert "freq" not in shown and "gap" not in shown and shown[0] == "time"
    assert tool._cfg["columns"] == shown                    # saved with the tool settings
    tool._toggle_column("freq")
    assert "freq" in tool.filelist.visible_columns()


def test_the_last_column_cannot_be_hidden_and_headings_follow_the_shown_columns(tk_root):
    window = tk.Toplevel(tk_root)
    try:
        table = key_tool.RecordingTable(window)
        table.pack(fill=tk.BOTH, expand=True)
        assert table.set_visible_columns([]) == ["time"]
        table.set_visible_columns(["time", "crc"])
        table.insert(tk.END, key_tool.recording_row(A, 1.0))
        window.geometry("900x200")
        window.update()
        x_crc = int(table.tree.column("time", "width")) + 10
        assert table.heading_at(x_crc, 5) == "crc"
    finally:
        window.destroy()
