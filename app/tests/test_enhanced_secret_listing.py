# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""記録確認ツール: 拡張秘話(SACCH 種別2)の録音を、秘話フラグが不明のヘッダでも秘話として表示・絞り込む。"""
import json
import struct

import key_tool
from test_key_tool_ui import tool


def recording(tmp_path, name, flag, msg_type, call_stat=1):
    day = tmp_path/"raw"/"2099-11-01"; edu = tmp_path/"edu"/"2099-11-01"
    day.mkdir(parents=True, exist_ok=True); edu.mkdir(parents=True, exist_ok=True)
    header = bytearray(struct.pack("<8sqqII16sB3x", b"T98RAW03", 351312500, 0, 4, 9, b"", flag))
    (day/(name+".t98raw")).write_bytes(bytes(header)+bytes(36))
    rows = [{"type": "frame", "F": 1, "missed": 0, "rich": {"F": 1, "parityOK": True, "M": 3},
             "sacch": {"crcOK": True, "userCode": 191, "makerCode": 0, "callStat": call_stat, "msgType": msg_type}}]*4
    (edu/(name+".jsonl")).write_text("\n".join(json.dumps(r) for r in rows)+"\n", encoding="utf-8")
    return str(day/(name+".t98raw"))


def test_unknown_header_with_enhanced_secret_control_is_secret_and_strengthened(tool, tmp_path, monkeypatch):
    monkeypatch.setattr(tool, "_manual_keys", lambda: ({}, {}, {}))
    monkeypatch.setattr(key_tool, "EDU_DIR", str(tmp_path/"edu"))      # never the real library
    tool._index = None
    enhanced = recording(tmp_path, "20991101_213238_000001_ch46_351312500_000000000001", 0, 2)
    plain = recording(tmp_path, "20991101_213300_000002_ch46_351312500_000000000002", 0, 1, call_stat=0)
    assert tool._file_field(enhanced, "secret") is True
    assert tool._file_field(plain, "secret") is False
    assert tool._file_field(enhanced, "secret_type") == key_tool.SECRET_TYPE_VALUES[1]
    assert tool._row_details(enhanced)["secret"] == "拡張秘話"
    only_secret = {"secret": ("inc", {True})}
    assert tool._passes_filters(enhanced, only_secret, None, None, None)
    assert not tool._passes_filters(plain, only_secret, None, None, None)
    assert tool._passes_filters(enhanced, {"secret_type": ("inc", {"強化秘話"})}, None, None, None)


def test_secret_column_menu_offers_enhanced_secret(tool, tmp_path, monkeypatch):
    monkeypatch.setattr(tool, "_manual_keys", lambda: ({}, {}, {}))
    monkeypatch.setattr(key_tool, "EDU_DIR", str(tmp_path/"edu"))
    tool._index = None
    enhanced = recording(tmp_path, "20991101_213238_000001_ch46_351312500_000000000001", 0, 2)
    plain = recording(tmp_path, "20991101_213300_000002_ch46_351312500_000000000002", 0, 1, call_stat=0)
    tool.files = [enhanced, plain]
    tool._refresh_files = lambda *a, **k: None
    menu = tool._header_menu("secret")
    labels = [menu.entrycget(i, "label") for i in range(menu.index("end")+1) if menu.type(i) == "cascade"]
    assert any("拡張秘話" in label and "(1)" in label for label in labels)
    tool._filters = {"secret": ("inc", {False})}
    tool._show_only_enhanced_secret()
    assert tool._filters == {"secret_type": ("inc", {key_tool.SECRET_TYPE_VALUES[1]})}
    assert tool._passes_filters(enhanced, None, None, None, None)
    assert not tool._passes_filters(plain, None, None, None, None)
    menu.destroy()


def test_secret_menu_filters_ralcwi_plain(tool, tmp_path, monkeypatch):
    monkeypatch.setattr(key_tool, "EDU_DIR", str(tmp_path/"edu"))
    tool._index = None
    plain = recording(tmp_path, "plain_ralcwi", 1, 1, call_stat=0)
    secret = recording(tmp_path, "secret_ralcwi", 2, 1)
    ambe = recording(tmp_path, "plain_ambe", 1, 1, call_stat=0)
    tool.files = [plain, secret, ambe]
    tool._refresh_files = lambda: None
    tool._filters = {"secret_type": ("inc", {"強化秘話"})}
    menu = tool._header_menu("secret")
    menu.invoke("RALCWI・平文だけ表示  (1)")
    assert [p for p in tool.files if tool._passes_filters(p, None, None, None, None)] == [plain]
    tool._clear_column_filter("secret")
    assert not tool._filters
    menu.destroy()
