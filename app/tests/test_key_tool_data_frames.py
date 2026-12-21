# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import json
import struct

import pytest

key_tool = pytest.importorskip("key_tool")
tk = key_tool.tk

BASE = "20261001_210735_880089_ch06_351062500_ef495b151c0d"
# Real 非音声2 (M=4) frame: TCH1 + TCH2 as stored in .t98raw (see test_tch_nonvoice.py).
DATA_FRAME = bytes.fromhex("abd49daac27136cb23d0e3c4f8cc6c07bd56519cc51a269540544fb85cde1319b71f25e0")
TCH1 = bytes.fromhex("d86654011f000c9fb613")
TCH2 = bytes.fromhex("24313a18618b2e0000c1")


def test_render_text_keeps_columns_for_binary_data():
    assert key_tool.render_text(b"AB\x00\x1fC", "ascii") == "AB··C"
    assert key_tool.render_text(b"\xff$1:", "ascii") == "�$1:"
    assert key_tool.render_text("位置".encode("shift_jis"), "shift_jis") == "位置"
    assert key_tool.render_text("位置".encode("utf-8"), "utf-8") == "位置"


def test_decode_data_frame_uses_rich_m_and_parity():
    bits = "".join(f"{b:08b}" for b in DATA_FRAME)
    frame = lambda m, ok=True, f=1: {"F": f, "rich": {"M": m, "parityOK": ok}}
    both = key_tool.decode_data_frame(frame(4), bits)
    assert [name for name, *_ in both] == ["TCH1", "TCH2"]
    assert key_tool.data_payload(both) == TCH1 + TCH2
    assert [n for n, *_ in key_tool.decode_data_frame(frame(1), bits)] == ["TCH1"]   # TCH2 is voice
    assert [n for n, *_ in key_tool.decode_data_frame(frame(2), bits)] == ["TCH2"]   # TCH1 is voice
    assert key_tool.decode_data_frame(frame(3), bits) == []                         # all voice
    assert key_tool.decode_data_frame(frame(4, ok=False), bits) == []               # M unreliable
    assert key_tool.decode_data_frame(frame(4, f=0), bits) == []                    # control frame
    assert key_tool.decode_data_frame(frame(4), "") == []                           # no bits recorded


def test_frame_span_compacts_runs():
    assert key_tool.FrameAnatomy._frame_span([1, 2, 3, 5, 7, 8]) == "#001–#003, #005, #007–#008"


@pytest.fixture
def anatomy(tk_root, tmp_path, monkeypatch):
    day = "2026-10-01"
    (tmp_path / "edu" / day).mkdir(parents=True)
    (tmp_path / "raw" / day).mkdir(parents=True)
    frames = [{"type": "frame", "F": 1, "rich": {"F": 1, "M": m, "parityOK": True},
               "sacch": {"crcOK": True, "callStat": 0, "userCode": 0, "makerCode": 0}} for m in (4, 4, 3)]
    (tmp_path / "edu" / day / f"{BASE}.jsonl").write_text("\n".join(map(json.dumps, frames)), encoding="utf-8")
    header = struct.pack("<8sqqII16sB3x", b"T98RAW03", 351062500, 0, 4, 9, b"", 0)
    voice = bytes(36)
    (tmp_path / "raw" / day / f"{BASE}.t98raw").write_bytes(header + DATA_FRAME + DATA_FRAME + voice)
    monkeypatch.setattr(key_tool, "EDU_DIR", str(tmp_path / "edu"))
    monkeypatch.setattr(key_tool, "RAW_DIR", str(tmp_path / "raw"))
    window = key_tool.FrameAnatomy(tk_root, target_base=BASE)
    window.update()
    yield window
    window.destroy()


def text_of(window):
    return window.detail.get("1.0", tk.END)


def test_anatomy_reads_tch_bits_from_raw_and_lists_data_frames(anatomy):
    assert [anatomy.framelist.get(i) for i in range(3)] == [
        "#000 DATA  データ2/2OK", "#001 DATA  データ2/2OK", "#002 VOICE CRCOK"]
    assert anatomy.framelist.itemcget(0, "foreground") == key_tool.FrameAnatomy.VALUE
    overview = text_of(anatomy)
    assert "── 非音声データ ──" in overview
    assert "TCH1  ×2  (#000–#001)  10byte" in overview and "TCH2  ×2  (#000–#001)  10byte" in overview
    assert (TCH1 + TCH2).hex(" ") in overview                    # the joined 20-byte message
    assert "$1:" in overview                                     # readable part of the text rendering


def test_anatomy_frame_detail_shows_hex_and_three_encodings(anatomy):
    anatomy.framelist.selection_set(0)
    anatomy._on_frame(None)
    text = text_of(anatomy)
    assert "非音声データ(M=4)" in text
    assert "HEX       " + TCH1.hex(" ") in text and "HEX       " + TCH2.hex(" ") in text
    for label in ("ASCII", "Shift_JIS", "UTF-8"):
        assert label in text
    assert "TCH1+TCH2 連結 (20byte)" in text
    bits = [line.strip() for a, b in zip(*[iter(anatomy.detail.tag_ranges("bits"))] * 2)
            for line in anatomy.detail.get(a, b).splitlines()]
    assert any(line.startswith("TCH1 ") and line.endswith("…") for line in bits)   # bits now from raw

    anatomy.framelist.selection_clear(0, tk.END)
    anatomy.framelist.selection_set(2)
    anatomy._on_frame(None)
    assert "AMBE+2 音声" in text_of(anatomy) and "非音声データ" not in text_of(anatomy)


def test_mismatched_raw_is_not_used(tk_root, tmp_path, monkeypatch, anatomy):
    raw = tmp_path / "raw" / "2026-10-01" / f"{BASE}.t98raw"
    raw.write_bytes(raw.read_bytes() + bytes(36))                # one frame more than the edu log
    anatomy.filelist.selection_clear(0, tk.END)
    anatomy.filelist.selection_set(0)
    anatomy._on_file(None)
    assert anatomy.decoded == [[], [], []]
    assert "raw が無いため" in text_of(anatomy)
