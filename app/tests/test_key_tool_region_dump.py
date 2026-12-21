# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Clickable frame regions and truthful byte/bit-to-value dumps."""
from collections import Counter

import pytest

import key_tool as k
from test_key_tool_anatomy import open_capture, voice, control, encoded_control, show, tagged
from test_soft_decoding import encode_sacch


def rich_bits(F=1, mode=3, direct=0):
    info = [F, 0, 0, (mode >> 2) & 1, (mode >> 1) & 1, mode & 1, direct]
    return "".join("11" if value else "00" for value in info + [sum(info) % 2])


def full_frame():
    info = "1" + "10" + "00000" + "01" + f"{7:09b}" + f"{3:07b}"
    return voice(sw="11110000111100001111", rich_bits=rich_bits(),
                 sacch_bits=encode_sacch(list(map(int, info))), tch1_bits="0" * 144, tch2_bits="1" * 144)


@pytest.mark.parametrize("region", ["SW", "RICH", "SACCH", "TCH1", "TCH2"])
def test_canvas_click_opens_the_requested_dump_and_marks_the_box(open_capture, region):
    window = open_capture([full_frame()])
    window.attributes("-alpha", 0.0)
    window.geometry("1100x720")
    window.deiconify()
    show(window, 0)
    left, top, right, bottom = window._bar_regions[region]
    window.bar.event_generate("<Button-1>", x=int((left + right) / 2), y=int(top + 5))
    window.update()
    assert window._selected_region == region
    text = window.detail.get("1.0", "end")
    assert f"{region} バイナリダンプ" in text
    dump = window.dump.get("1.0", "end")
    assert "受信フレームに沿ったバイト表示" in dump
    assert "b7....b0" in dump and "ASCII" in dump
    assert window.dump.winfo_ismapped() and window.detail.winfo_ismapped()
    rectangle = window.bar.find_withtag("region_" + region)[0]
    assert float(window.bar.itemcget(rectangle, "width")) == 3
    assert not hasattr(window, "csm_view")


def test_rich_dump_keeps_frame_byte_alignment_and_decodes_the_received_values(open_capture):
    frame = voice(sw="11110000111100001111", rich_bits="1000001010100000")
    window = open_capture([frame])
    show(window, 0)
    window._select_region("RICH")
    whole = "".join(window._section_bits(0, name) or "?" * length for name, length, _ink in window.LAYOUT)
    rows = window._dump_rows(whole, 20, 35)
    assert [(row["byte"], row["hex"], row["bits"]) for row in rows] == [
        (2, "F8", "11111000"), (3, "2A", "00101010"), (4, "0?", "0000????")]
    assert rows[0]["selected"] == [False] * 4 + [True] * 4
    assert rows[2]["selected"] == [True] * 4 + [False] * 4
    text = window.detail.get("1.0", "end")
    assert "F: 10 → 1" in text and "M: 101010 → 7" in text
    assert "記録された解釈値と受信ビットの再解析結果は異なります" in text
    assert window.frames[0]["rich"]["M"] == 3  # inspecting never overwrites the recorded result


def test_sw_partial_byte_is_not_zero_padded(open_capture):
    window = open_capture([voice(sw="11110000111100001111")])
    show(window, 0)
    window._select_region("SW")
    text = window.detail.get("1.0", "end")
    assert "0xF0F0F（20bit" in text
    dump = window.dump.get("1.0", "end")
    assert "BIN  11110000 11110000 1111" in dump
    assert "0x02  F?" in dump  # low nibble belongs to unrecorded RICH, not SW padding
    assert "? = 未記録" in dump


def test_sacch_dump_decodes_received_bits_and_marks_decoded_byte_fields(open_capture):
    window = open_capture([full_frame()])
    show(window, 0)
    window._select_region("SACCH")
    text = window.detail.get("1.0", "end")
    assert "SACCH復号後（受信60bitを硬判定で再解析）" in text
    assert "CRC6: OK" in text
    assert "ユーザコード(UC): 000000111 → 7" in text
    assert "メーカ: 0000011 → 3" in text
    assert "byte 0x01:b5〜0x02:b5" in text
    assert "0x04  0-" in text  # 36 decoded bits: absent low nibble remains absent
    assert "受信フレームのbyte番号とは別" in text


def test_missing_sacch_is_shown_as_missing_and_reference_values_are_labelled(open_capture):
    window = open_capture([voice()])
    show(window, 0)
    window._select_region("SACCH")
    text = window.detail.get("1.0", "end")
    assert "この領域の受信ビットは未記録" in text
    assert "SACCH復号後の参考図" in text
    dump = window.dump.get("1.0", "end")
    assert "元のバイナリは、この記録には保存されていません" in dump
    assert "??" not in dump and "BIN" not in dump
    assert str(window.copy_bits.cget("state")) == "disabled"
    assert "ユーザコード(UC): 000000111 → 7" in text


def test_pich_dump_highlights_csm_inside_the_actual_decoded_bytes(open_capture):
    window = open_capture([encoded_control("200000001")])
    show(window, 0)
    window._select_region("TCH1")
    text = window.detail.get("1.0", "end")
    assert "TCH1 PICH復号後（受信144bitを硬判定で再解析）" in text
    assert "CRC12: OK" in text and "200000001 (局A)" in text
    assert "0x00  20" in text and "0x04  10" in text
    marked = "".join(tagged(window, "bit_csm"))
    assert marked.startswith("".join(f"{int(d):04b}" for d in "200000001"))
    assert "byte 0x00:b7〜0x04:b4" in text


def test_tch2_only_is_not_misread_as_tch1_or_used_as_a_pich_confirmation(open_capture):
    frame = encoded_control("200000001")
    frame["tch2_bits"] = frame.pop("tch1_bits")
    window = open_capture([frame])
    show(window, 0)
    assert window._section_bits(0, "TCH1") == ""
    assert window._section_bits(0, "TCH2") == frame["tch2_bits"]
    window._select_region("TCH1")
    text = window.detail.get("1.0", "end")
    assert "復号後ダンプは表示できません" in text
    assert "CSMのビット列を記録値から再構成しません" in text
    assert "PICH復号後の参考図" not in text
    assert tagged(window, "bit_csm") == []
    window._select_region("TCH2")
    assert "この領域の受信ビットは未記録" not in window.detail.get("1.0", "end")


def test_voice_bit_colours_follow_the_codecs_interleave_map(open_capture):
    from vendor.ambe2 import bitio
    words = bitio.encode_u([0x123, 0x456, 0x321, 0x1234])
    bits = "".join(f"{byte:08b}" for byte in bitio.c_to_dibit36(words))
    window = open_capture([voice(tch1_bits=bits * 2)])
    show(window, 0)
    window._select_region("TCH1")
    tags = window._voice_received_tags(0, "TCH1")
    assert Counter(tags.values()) == {"voice_C0":48, "voice_C1":46, "voice_C2":22, "voice_C3":28}
    text = window.detail.get("1.0", "end")
    assert "音声ブロック: 9byte / 72bitずつの2ブロック" in text
    assert all(f"0x{value:X} ({value})" in text for value in words)
    assert "FEC訂正距離: C0=0 / C1=0" in text
    assert "振幅・周波数そのものではありません" in text


def test_selected_region_tracks_frame_changes_and_full_view_can_be_restored(open_capture):
    window = open_capture([voice(sw="0" * 20), voice(sw="1" * 20)])
    show(window, 0)
    window._select_region("SW")
    assert "SW値: 0x00000" in window.detail.get("1.0", "end")
    show(window, 1)
    assert "SW バイナリダンプ" in window.detail.get("1.0", "end")
    assert "SW値: 0xFFFFF" in window.detail.get("1.0", "end")
    window._show_full_frame()
    assert window._selected_region is None
    assert "■ SW" in window.detail.get("1.0", "end")
    assert "SW バイナリダンプ" not in window.detail.get("1.0", "end")
    assert str(window.dump_host) not in window.pages.panes()


def test_nonvoice_tch_payload_is_decoded_as_data_not_voice(open_capture):
    from test_tch_nonvoice import encode_coded_tch
    payload = b"STD-T98 OK"
    window = open_capture([voice(rich={"F":1,"M":4,"parityOK":True}, tch2_bits=encode_coded_tch(payload))])
    show(window, 0)
    window._select_region("TCH2")
    text = window.detail.get("1.0", "end")
    assert "TCH2 非音声データ復号後" in text
    assert "CRC12: OK" in text
    assert payload.hex(" ") in text and "STD-T98 OK" in text
    assert "音声ブロック" not in text


def test_box_before_frame_selection_and_invalid_bits_are_safe(open_capture):
    window = open_capture([voice(sw="1010", rich_bits="x" * 16)])
    window._select_region("SW")
    assert window._selected_region is None
    assert "先に左側" in window.region_status.cget("text")
    show(window, 0)
    window._select_region("RICH")
    assert "未記録 / 完全なビット列なし" in window.detail.get("1.0", "end")
    window._cycle_region(1)
    assert window._selected_region == "SACCH"
