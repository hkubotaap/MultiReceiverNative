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

from app.usage_monitor import PermitRule, load_rules, save_rules  # noqa: E402


@pytest.fixture
def editor_factory(tk_root, tmp_path, monkeypatch):
    monkeypatch.setattr(key_tool, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(tk_root, "alias", {"100000123": "警備A"}, raising=False)  # the root is shared
    made = []

    def make(preset=None):
        editor = key_tool.PermitRuleEditor(tk_root, preset=preset)
        made.append(editor)
        return editor

    yield make, tmp_path / "permit_rules.csv"
    for editor in made:
        editor.destroy()


def fill(editor, csm="", uc="", key="", ch="", secret="任意", note=""):
    for name, value in (("csm", csm), ("uc", uc), ("key", key), ("ch", ch), ("secret", secret), ("note", note)):
        editor.vars[name].set(value)


def test_add_update_delete_write_the_shared_rules_file(editor_factory):
    make, path = editor_factory
    editor = make()
    fill(editor, "100000123", "12", "", "3R15", "OFF", "警備A")
    editor._add()
    fill(editor, "100000123", "12", "4321", "3R CH16", "ON")
    editor._add()
    rules, errors = load_rules(path)
    assert errors == [] and [r.channels for r in rules] == [{"3R15"}, {"3R16"}]
    assert editor.tree.item("0", "values")[1] == "警備A"   # alias column

    editor.tree.selection_set("1")
    editor._on_sel(None)
    assert editor.vars["key"].get() == "4321" and editor.vars["secret"].get() == "ON"
    editor.vars["uc"].set("12,13")
    editor._update()
    assert load_rules(path)[0][1].user_codes == {12, 13}

    editor.tree.selection_set("0")
    editor._delete()
    assert [r.keys for r in load_rules(path)[0]] == [{4321}]


def test_invalid_or_duplicate_input_is_not_saved(editor_factory):
    make, path = editor_factory
    save_rules(path, [PermitRule.parse("1", "5")])
    editor = make()
    fill(editor, "1", "999")
    editor._add()
    assert "UC" in editor.status.cget("text")
    fill(editor, "1", "5")
    editor._add()
    assert "すでに" in editor.status.cget("text")
    assert load_rules(path)[0] == [PermitRule.parse("1", "5")]


def test_preset_from_recording_fills_the_form(editor_factory):
    make, _ = editor_factory
    editor = make(preset=("100000123", "12", "4321", "3R15", "ON", "警備A"))
    assert [editor.vars[n].get() for n in ("csm", "uc", "key", "ch", "secret", "note")] == [
        "100000123", "12", "4321", "3R15", "ON", "警備A"]


def test_permit_channel_text_uses_plan_label_or_mhz():
    assert key_tool.permit_channel_text(351_287_500) == "3R15"
    assert key_tool.permit_channel_text(123_456_000) == "123.45600"
    assert key_tool.permit_channel_text(0) == ""


def test_add_dates_new_rows_and_update_keeps_the_date(editor_factory):
    import time as _time
    make, path = editor_factory
    save_rules(path, [PermitRule.parse("A", "12", registered="2026-10-01")])
    editor = make()
    assert editor.tree.item("0", "values")[-1] == "2026-10-01"
    editor.tree.selection_set("0")
    editor._on_sel(None)
    editor.vars["uc"].set("12,13")
    editor._update()
    fill(editor, "B", "5")
    editor._add()
    assert [r.registered for r in load_rules(path)[0]] == ["2026-10-01", _time.strftime("%Y-%m-%d")]
