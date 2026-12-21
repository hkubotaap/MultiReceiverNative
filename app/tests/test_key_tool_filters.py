# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Filter correctness across scans, input validation, editing and templates."""
import queue
from types import SimpleNamespace

import pytest

k = pytest.importorskip("key_tool")


@pytest.mark.parametrize("text,is_end,expected", [
    ("2026", False, "20260101000000"),
    ("2026", True, "20261231235959"),
    ("2026-02", True, "20260228235959"),
    ("2024-02", True, "20240229235959"),
    ("2026-10-08", False, "20261008000000"),
    ("2026-10-08", True, "20261008235959"),
    ("2026-10-08 12", True, "20261008125959"),
    ("2026-10-08 12:34", False, "20261008123400"),
    ("2026-10-08 12:34", True, "20261008123459"),
    ("2026-10-08 12:34:56", True, "20261008123456"),
    ("2026/10/8 1:2:3", False, "20261008010203"),
    (" 2026-10-08T12:34:56 ", False, "20261008123456"),
])
def test_datetime_bounds_use_real_calendar_dates(text, is_end, expected):
    assert k.KeyTool.parse_dt_key(text, is_end) == expected


@pytest.mark.parametrize("text", [
    "", "2026-13-01", "2026-00-08", "2026-02-30", "2026-02-29",
    "2026-10-00", "2026-10-08 24:00", "2026-10-08 12:60", "2026-10-08 12:34:60",
    "abc2026-10-08xyz", "2026-10-08 12:34:56 extra", "0000-01-01",
])
def test_invalid_datetime_is_rejected(text):
    assert k.KeyTool.parse_dt_key(text, False) is None
    assert k.KeyTool.parse_dt_key(text, True) is None


class ScanTool:
    _refresh_files = k.KeyTool._refresh_files
    _populate_files = k.KeyTool._populate_files
    _set_list_ready = k.KeyTool._set_list_ready
    _passes_filters = k.KeyTool._passes_filters
    _show_filter_progress = k.KeyTool._show_filter_progress
    _save_index = k.KeyTool._save_index
    _prepare_listing = k.KeyTool._prepare_listing
    _listing_tick = k.KeyTool._listing_tick
    LISTING_SLOW_S = k.KeyTool.LISTING_SLOW_S
    _listing_stage = None

    def __init__(self):
        self.qminvar = SimpleNamespace(get=lambda: 60)
        self.hidelowvar = SimpleNamespace(get=lambda: False)
        self._filters, self._dur_filter = {}, None
        self._time_filter = ("20261008000000", "20261008235959")
        self._list_gen = 0
        self._sort_gen = 0
        self.filelist = SimpleNamespace(show_busy=lambda *a, **kw: None, hide_busy=lambda: None)
        self._dur_cache, self._hdr_cache, self._sec_cache, self._size_seen = {}, {}, {}, {}
        self.files = ["old recording"]
        self.posted = queue.Queue()
        self.filterlabel = SimpleNamespace(config=lambda **kw: None)

    def _post(self, callback): self.posted.put(callback)
    def _show_sorted(self, files): self.files = files
    def _filter_summary(self): return "test condition"
    def _file_field(self, path, field): return None


PATHS = ["20261008_000000_a.t98raw", "20261008_235959_b.t98raw", "20261009_120000_c.t98raw"]


def test_time_range_alone_filters_records_and_reports_only_completed_count(monkeypatch):
    monkeypatch.setattr(k, "_list_files", lambda *args: PATHS)
    tool = ScanTool()
    counts = []
    tool._refresh_files(on_complete=counts.append)
    assert counts == [] and tool.files == ["old recording"]
    tool.posted.get(timeout=3)()
    assert set(tool.files) == set(PATHS[:2])
    assert counts == [2]


def test_only_latest_scan_can_change_rows_or_completion_count(monkeypatch):
    monkeypatch.setattr(k, "_list_files", lambda *args: PATHS)
    tool = ScanTool()
    old_counts, new_counts = [], []
    tool._refresh_files(on_complete=old_counts.append)
    old_result = tool.posted.get(timeout=3)
    tool._time_filter = ("20261009000000", "20261009235959")
    tool._refresh_files(on_complete=new_counts.append)
    new_result = tool.posted.get(timeout=3)
    old_result()
    assert tool.files == ["old recording"]
    new_result()
    assert tool.files == PATHS[2:]
    assert old_counts == [None] and new_counts == [1]


def test_no_conditions_still_report_the_completed_count(monkeypatch):
    monkeypatch.setattr(k, "_list_files", lambda *args: PATHS)
    tool = ScanTool()
    tool._time_filter = None
    counts = []
    tool._refresh_files(on_complete=counts.append)
    assert tool.files == ["old recording"] and counts == []   # listing runs in the background
    tool.posted.get(timeout=3)()
    assert set(tool.files) == set(PATHS) and counts == [3]
    assert tool.posted.empty()


class HeaderScanTool(ScanTool):
    _file_field = k.KeyTool._file_field
    _header_cached = k.KeyTool._header_cached
    _raw_duration = k.KeyTool._raw_duration
    _raw_duration_calc = k.KeyTool._raw_duration_calc


def test_recording_in_progress_is_reread_after_its_header_is_completed(tmp_path, monkeypatch):
    # The recorder creates the raw with secret=0 (unknown) and patches it while recording.
    import struct
    path = tmp_path / "20261009_120000_000000_ch28_351200000_abc.t98raw"
    header = bytearray(struct.pack("<8sqqII16sB3x", b"T98RAW03", 351200000, 0, 4, 9, b"", 0))
    path.write_bytes(bytes(header))
    monkeypatch.setattr(k, "RAW_DIR", str(tmp_path))
    tool = HeaderScanTool()
    tool._time_filter = None
    tool._filters = {"secret": ("inc", {False})}
    tool._refresh_files()
    tool.posted.get(timeout=3)()
    assert tool.files == []                       # still unknown → hidden
    header[48] = 1                                # SACCH said plaintext; frames appended
    path.write_bytes(bytes(header) + bytes(36 * 25))
    tool._refresh_files()
    tool.posted.get(timeout=3)()
    assert tool.files == [str(path)]
    assert tool._raw_duration(str(path)) == pytest.approx(2.0)


class DialogApp(k.tk.Toplevel):
    _FIELD_LABEL = k.KeyTool._FIELD_LABEL
    _apply_filter_spec = k.KeyTool._apply_filter_spec

    def __init__(self, root, filters, time_range):
        super().__init__(root)
        self.withdraw()
        self._filters, self._time_filter, self._dur_filter = filters, time_range, None
        self.alias, self.user_alias, self.makers = {}, {}, {}
        self.hidelowvar = k.tk.BooleanVar(self, value=True)
        self.files = ["previous"] * 12
        self.requests = []

    def _refresh_files(self, on_complete=None):
        self.requests.append((dict(self._filters), self._dur_filter, self._time_filter, on_complete))


@pytest.fixture
def open_dialog(tk_root, monkeypatch):
    monkeypatch.setattr(k, "load_filter_templates", lambda: {})
    owned = []
    def open_window(filters=None, time_range=None):
        app = DialogApp(tk_root, filters or {}, time_range)
        dialog = k.FilterDialog(app)
        dialog.withdraw()
        owned.append((app, dialog))
        return app, dialog
    yield open_window
    for app, dialog in owned:
        if dialog.winfo_exists():
            dialog.destroy()
        app.destroy()


def test_reversed_range_cannot_apply_or_replace_current_conditions(open_dialog):
    app, dialog = open_dialog({"user": ("inc", {7})})
    dialog.tfrom.set("2026-10-09")
    dialog.tto.set("2026-10-08")
    assert dialog._apply() is False
    assert "開始は終了以前" in dialog.status.cget("text")
    assert app.requests == [] and app._filters == {"user": ("inc", {7})}


def test_reopening_and_reapplying_preserves_seconds(open_dialog):
    span = ("20261008123456", "20261008124512")
    app, dialog = open_dialog(time_range=span)
    assert dialog.tfrom.get() == "2026-10-08 12:34:56"
    assert dialog.tto.get() == "2026-10-08 12:45:12"
    assert dialog._apply() is True
    assert app._time_filter == span
    assert "12:34:56" in k.KeyTool._fmt_dt_key(span[0])


@pytest.mark.parametrize("mode", ["inc", "exc"])
def test_unknown_and_known_values_survive_dialog_roundtrip(open_dialog, mode):
    filters = {"user": (mode, {None, 7}), "maker": (mode, {None}),
               "freq": (mode, {None, 351275001}), "csm": (mode, {"", "200000001"})}
    app, dialog = open_dialog(filters)
    assert all(variable.get() for variable in dialog.unknown_vars.values())
    assert "None" not in dialog.rows["user"][1].get()
    spec, dur, bad, span = dialog._collect()
    assert bad == [] and spec == filters
    assert dialog._apply() is True
    assert app._filters == filters


def test_completion_count_waits_for_scan_and_stale_callback_is_ignored(open_dialog):
    app, dialog = open_dialog()
    assert dialog._apply() is True
    first_complete = app.requests[-1][3]
    assert dialog.status.cget("text") == "絞り込み中..."
    dialog.rows["user"][0].set("含む")
    dialog.rows["user"][1].set("7")
    dialog._apply()
    first_complete(12)
    assert dialog.status.cget("text") == "絞り込み中..."
    app.requests[-1][3](0)
    assert dialog.status.cget("text") == "適用しました(0件)"


def test_closed_dialog_ignores_completion(open_dialog):
    app, dialog = open_dialog()
    dialog._apply()
    callback = app.requests[-1][3]
    dialog.destroy()
    callback(3)


def test_template_preserves_unknown_values_and_seconds(open_dialog, monkeypatch):
    filters = {"user": ("inc", {None, 7}), "freq": ("exc", {None, 351275001})}
    span = ("20261008123456", "20261008124512")
    app, dialog = open_dialog(filters, span)
    templates = {}
    monkeypatch.setattr(k, "load_filter_templates", lambda: dict(templates))
    monkeypatch.setattr(k, "save_filter_templates", lambda value: templates.update(value))
    dialog.tpl_name.set("sample")
    dialog._tpl_save()
    dialog.rows["user"][1].set("99")
    dialog.unknown_vars["user"].set(False)
    dialog.tfrom.set("")
    dialog._tpl_load()
    assert app._filters == filters and app._time_filter == span
    assert dialog.status.cget("text") == "絞り込み中..."
    app.requests[-1][3](2)
    assert dialog.status.cget("text") == "読込・適用: sample(2件)"


def test_invalid_template_cannot_report_a_successful_apply(open_dialog, monkeypatch):
    app, dialog = open_dialog()
    monkeypatch.setattr(k, "load_filter_templates", lambda: {
        "bad": {"time_range": ["20261301000000", "20261301235959"]}})
    dialog.tpl_name.set("bad")
    dialog._tpl_load()
    assert "無効な値" in dialog.status.cget("text")
    assert app.requests == []


def test_clear_keeps_existing_date_quality_and_message_as_requested(open_dialog):
    app, dialog = open_dialog({"date": ("inc", {"20261008"}), "user": ("inc", {None, 7})})
    dialog._clear()
    assert app._filters == {"date": ("inc", {"20261008"})}
    assert app.hidelowvar.get()
    assert dialog.status.cget("text") == "全解除しました"
    assert not any(variable.get() for variable in dialog.unknown_vars.values())


def test_datetime_example_does_not_overlap_the_end_input(open_dialog):
    app, dialog = open_dialog()
    app.attributes("-alpha", 0.0)
    dialog.attributes("-alpha", 0.0)
    app.deiconify()
    dialog.deiconify()
    dialog.notebook.select(4)        # 日時・長さ
    dialog.update()

    def descendants(widget):
        for child in widget.winfo_children():
            yield child
            yield from descendants(child)
    end_input = next(widget for widget in descendants(dialog)
                     if isinstance(widget, (k.tk.Entry, k.ttk.Entry)) and str(widget.cget("textvariable")) == str(dialog.tto))
    example = next(widget for widget in descendants(dialog)
                   if isinstance(widget, (k.tk.Label, k.ttk.Label)) and str(widget.cget("text")).startswith("秒も指定可"))
    assert example.winfo_rooty() >= end_input.winfo_rooty() + end_input.winfo_height()


@pytest.mark.parametrize("field,value", [("freq", "inf"), ("freq", "1e309"), ("freq", "nan"),
                                         ("user", "-1"), ("maker", "-1")])
def test_invalid_numeric_values_do_not_start_a_filter_scan(open_dialog, field, value):
    app, dialog = open_dialog()
    dialog.rows[field][0].set("含む")
    dialog.rows[field][1].set(value)
    assert dialog._apply() is False
    assert app.requests == []


class ColoringTool:
    _start_coloring = k.KeyTool._start_coloring
    _apply_colors = k.KeyTool._apply_colors
    _set_list_ready = k.KeyTool._set_list_ready
    _populate_files = k.KeyTool._populate_files

    def __init__(self, count):
        import threading
        self.files = [f"20261008_{i:06d}_a.t98raw" for i in range(count)]
        self._color_gen = 0
        self._list_gen = 1
        self._list_ready = threading.Event()
        self._listed_once = False
        self._filter_completion = None
        self.posted = queue.Queue()
        self.applied = []
        self.levels_refreshed = 0
        self.filelist = SimpleNamespace(update_rows=lambda items: self.applied.append(len(items)),
                                        hide_busy=lambda: None)
        self._levels = SimpleNamespace(refresh=lambda: setattr(self, "levels_refreshed", self.levels_refreshed + 1))

    def _post(self, callback): self.posted.put(callback)
    def _row_details(self, path): return {"csm": path}
    def _save_index(self): pass
    def _show_sorted(self, files): self.files = files


def test_the_slow_prewarm_waits_until_the_row_details_are_on_screen():
    tool = ColoringTool(k.COLOR_FIRST_ROWS + 50)
    tool._start_coloring()
    tool.posted.get(timeout=3)()                      # the first rows
    assert tool.applied == [k.COLOR_FIRST_ROWS] and not tool._list_ready.is_set()
    tool.posted.get(timeout=3)()                      # all the others, in one go
    assert tool.applied == [k.COLOR_FIRST_ROWS, 50] and tool._list_ready.is_set()
    assert tool.levels_refreshed == 1                 # the call log is looked at again once per list update


def test_a_listing_with_no_rows_starts_the_prewarm_at_once():
    tool = ColoringTool(0)
    tool._populate_files(1, [])
    assert tool._list_ready.is_set()


def test_a_superseded_coloring_never_opens_the_prewarm():
    tool = ColoringTool(k.COLOR_FIRST_ROWS + 50)
    tool._start_coloring()
    first = tool.posted.get(timeout=3)
    tool._color_gen += 1                              # a newer list update arrives before the first rows are shown
    first()
    assert tool.applied == []                         # the old result is dropped...
    import time
    time.sleep(0.3)
    assert tool.posted.empty() and not tool._list_ready.is_set()    # ...and nothing later opens the prewarm


def test_the_rest_of_a_superseded_coloring_is_dropped_too():
    tool = ColoringTool(k.COLOR_FIRST_ROWS + 50)
    tool._start_coloring()
    tool.posted.get(timeout=3)()
    rest = tool.posted.get(timeout=3)
    tool._color_gen += 1
    rest()
    assert tool.applied == [k.COLOR_FIRST_ROWS] and not tool._list_ready.is_set()
