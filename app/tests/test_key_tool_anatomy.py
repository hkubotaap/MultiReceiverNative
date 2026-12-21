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
Anatomy = key_tool.FrameAnatomy


def contrast(fg, bg):
    def lum(colour):
        r, g, b = (int(colour.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4))
        f = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
        return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)
    high, low = sorted((lum(fg), lum(bg)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_palette_text_meets_wcag_aa_contrast():
    for name, _bits, ink in Anatomy.LAYOUT:
        assert contrast(ink, "#ffffff") >= 4.5, name                 # headings in the detail text
        assert contrast(ink, Anatomy.FILL[name]) >= 4.5, name        # labels inside the frame bar
    for ink in (Anatomy.DIM, Anatomy.VALUE, Anatomy.OK_INK, Anatomy.NG_INK, Anatomy.NOTE_INK):
        assert contrast(ink, "#ffffff") >= 4.5, ink
        assert contrast(ink, "#f0f0f0") >= 4.5, ink                  # also on the grey window


@pytest.fixture
def anatomy(tk_root, tmp_path, monkeypatch):
    day = tmp_path / "edu" / "2026-10-02"
    day.mkdir(parents=True)
    frames = [
        {"type": "header", "freq_hz": 351275000, "baud": 2400},
        {"F": 0, "t": 1.5, "sw": "1" * 20, "rich_bits": "0" * 16, "sacch_bits": "",
         "rich": {"F": 0, "M": 3, "D": 0, "parityOK": True}, "pich": {"crcOK": True, "csm": "200100002"},
         "tch1_bits": "01" * 72, "tch2_bits": "10" * 72},
        {"F": 1, "rich": {"F": 1, "M": 3, "D": 0, "parityOK": True},
         "sacch": {"crcOK": True, "callStat": 1, "msgType": 0, "userCode": 12, "makerCode": 3}},
        {"F": 1, "rich": {"F": 1, "M": 3, "D": 0, "parityOK": False},
         "sacch": {"crcOK": False, "userCode": 99, "makerCode": 9}},
    ]
    (day / "20261002_004914_283138_ch40_351275000_0699ef087314.jsonl").write_text(
        "\n".join(json.dumps(f) for f in frames), encoding="utf-8")
    monkeypatch.setattr(key_tool, "EDU_DIR", str(tmp_path / "edu"))
    monkeypatch.setattr(key_tool, "RAW_DIR", str(tmp_path / "raw"))
    window = Anatomy(tk_root)
    window.geometry("1100x700")
    window.update()
    window.filelist.selection_set(0)
    window._on_file(None)
    yield window
    window.destroy()


def show(window, index):
    window.framelist.selection_clear(0, tk.END)
    window.framelist.selection_set(index)
    window._on_frame(None)
    window.update()
    return window.detail.get("1.0", tk.END)


def tagged(window, tag):
    ranges = window.detail.tag_ranges(tag)
    return [window.detail.get(a, b) for a, b in zip(ranges[0::2], ranges[1::2])]


def test_frame_list_marks_control_and_crc_ng_frames(anatomy):
    colours = [anatomy.framelist.itemcget(i, "foreground") for i in range(anatomy.framelist.size())]
    assert colours == [Anatomy.NOTE_INK, "", Anatomy.NG_INK]


def test_detail_uses_readable_tags_and_skips_missing_bits(anatomy):
    text = show(anatomy, 0)                                   # control frame with bits recorded
    assert "t=1.5" in text
    # Adjacent ranges with the same tag merge in Tk, so compare line by line.
    bits = [line.strip() for chunk in tagged(anatomy, "bits") for line in chunk.splitlines()]
    assert bits == ["1" * 20, "0" * 16, "TCH1 " + "01" * 32 + "…", "TCH2 " + "10" * 32 + "…"]  # no empty SACCH line
    assert "200100002" in tagged(anatomy, "val")

    text = show(anatomy, 1)                                   # voice frame, no bits recorded
    assert tagged(anatomy, "bits") == [] and "t=None" not in text
    assert "12" in tagged(anatomy, "val") and "OK" in tagged(anatomy, "ok")
    assert any("★秘話ON" in n for n in tagged(anatomy, "note"))

    show(anatomy, 2)                                          # CRC NG frame
    assert "NG" in tagged(anatomy, "ng")


def test_frame_bar_labels_every_segment_including_narrow_rich(anatomy):
    show(anatomy, 1)
    labels = [anatomy.bar.itemcget(i, "text") for i in anatomy.bar.find_all() if anatomy.bar.type(i) == "text"]
    for name in ("SW", "RICH", "SACCH", "TCH1", "TCH2", "● 通話フレーム F=1"):
        assert name in labels
    bottom = max(anatomy.bar.bbox(i)[3] for i in anatomy.bar.find_all())
    assert bottom <= int(anatomy.bar.cget("height"))           # caption is not clipped


@pytest.fixture
def open_capture(tk_root, tmp_path, monkeypatch):
    day = "2026-10-08"
    edu = tmp_path / "edu" / day
    raw = tmp_path / "raw" / day
    edu.mkdir(parents=True)
    raw.mkdir(parents=True)
    monkeypatch.setattr(key_tool, "EDU_DIR", str(tmp_path / "edu"))
    monkeypatch.setattr(key_tool, "RAW_DIR", str(tmp_path / "raw"))
    monkeypatch.setattr(key_tool, "load_csm_alias", lambda: {"200000001": "局A", "200000002": "局B"})
    monkeypatch.setattr(key_tool, "load_user_alias", lambda: {7: "運用グループ"})
    monkeypatch.setattr(key_tool, "load_maker_codes", lambda: {3: "テストメーカー"})
    windows = []
    def open_window(frames, header=None, raw_csm=None, version=3):
        base = f"20261008_1200{len(windows):02d}_000000_ch13_351275000_anatomy"
        rows = ([{"type": "header", **header}] if header is not None else []) + frames
        (edu / (base + ".jsonl")).write_text("\n".join(json.dumps(fr) for fr in rows), encoding="utf-8")
        if raw_csm is not None:
            common = struct.pack("<8sqqII", f"T98RAW0{version}".encode("ascii"), 351275000, 1700000000000, 4, 9)
            blob = common + (raw_csm.encode("ascii").ljust(16, b"\0") if version >= 2 else b"")
            if version >= 3:
                blob += bytes((2, 0, 0, 0))
            (raw / (base + ".t98raw")).write_bytes(blob + bytes(36 * len(frames)))
        window = Anatomy(tk_root, target_base=base)
        window.withdraw()
        window.update()
        windows.append(window)
        return window
    yield open_window
    for window in windows:
        window.destroy()


def voice(**extra):
    return {"F": 1, "rich": {"F": 1, "M": 3, "parityOK": True},
            "sacch": {"crcOK": True, "callStat": 0, "userCode": 7, "makerCode": 3}, **extra}


def control(csm, crc=True, parity=True):
    return {"F": 0, "rich": {"F": 0, "M": 3, "D": 0, "parityOK": parity},
            "pich": {"crcOK": crc, "csm": csm}}


def test_voice_only_recording_shows_raw_csm_next_to_frame_number(open_capture):
    window = open_capture([voice()], raw_csm="200000001")
    text = show(window, 0)
    top = text.split("■ SW", 1)[0]
    assert top.startswith("フレーム #000")
    assert "CSM（局識別）= 200000001" in top and "局別名: 局A" in top
    assert "rawヘッダ（録音共通情報）" in top
    assert "351.27500 MHz" in top and "3R CH13" in top
    assert "録音形式: T98RAW03" in top and "録音開始:" in top
    assert "録音共通の秘話フラグ: 秘話" in top
    assert "運用グループ" in text and "テストメーカー" in text
    assert "TCHビット取得元: 対応するraw録音" in text


def test_csm_uses_previous_checked_pich_without_looking_ahead(open_capture):
    window = open_capture([voice(), control("200000001"), voice()])
    assert "CSM（局識別）= 不明" in show(window, 0)
    assert "200000001" not in show(window, 0)
    text = show(window, 2)
    assert "CSM（局識別）= 200000001" in text
    assert "PICH フレーム #001" in text


@pytest.mark.parametrize("crc,parity", [(False, True), (True, False)])
def test_bad_control_identity_does_not_replace_previous_csm(open_capture, crc, parity):
    window = open_capture([control("200000001"), control("200000002", crc, parity), voice()])
    text = show(window, 1)
    assert "CSM（局識別）= 200000001" in text
    assert "参考の生値: 200000002" in text
    assert not any("200000002" in value for value in tagged(window, "val"))
    assert "CSM（局識別）= 200000001" in show(window, 2)


def test_non_bcd_csm_is_reference_only_even_if_crc_passed(open_capture):
    window = open_capture([control("2A0000001"), voice()])
    text = show(window, 0)
    assert "CSM（局識別）= 不明" in text
    assert "CSMが9桁BCDではない" in text
    assert not any("2A0000001" in value for value in tagged(window, "val"))
    assert "CSM（局識別）= 不明" in show(window, 1)


def test_decoder_field_names_and_quality_diagnostics_are_explained(open_capture):
    window = open_capture([
        {"F": 0, "rich": {"F": 0, "M": 3, "D": 0, "Parity_OK": True},
         "pich": {"CRC_OK": True, "CSM": "200000001", "BitErrors": 2,
                  "CRC_Recv": "1" * 12, "CRC_Calc": "1" * 12, "Reserve": "0" * 44}},
        {"F": 1, "rich": {"F": 1, "M": 3, "D": 0, "Parity_OK": True, "Res1": 0, "Res2": 0, "Parity": 1},
         "sacch": {"F": 1, "Wr": 2, "CRC_OK": True, "MsgType": 0, "CallStat": 1,
                   "UserCode": 7, "MakerCode": 3, "BitErrors": 3, "CRC_Recv": "101010", "CRC_Calc": "101010"}}
    ])
    assert "CSM（局識別）= 200000001" in show(window, 1)
    text = show(window, 0)
    assert "訂正指標 BitErrors=2" in text and "受信CRC=" + "1" * 12 in text
    assert "CSM以外の残りのビット Reserve=" in text
    text = show(window, 1)
    for value in ("予約1=0", "予約2=0", "パリティビット=1", "SACCH F=1", "Wr=2",
                  "訂正指標 BitErrors=3", "受信CRC=101010", "算出CRC=101010", "情報26bit"):
        assert value in text
    assert "運用グループ" in text and "テストメーカー" in text


def test_reception_sequence_loss_and_soft_decision_counts_have_distinct_meanings(open_capture):
    soft = {"blocks": bytes(36).hex(), "errors": [[1, 3], [0, 2], [2, 4], [0, 0]]}
    window = open_capture([voice(seq=100, missed=2, recovered=True, soft_fec=soft)], header={"freq_hz":351275000, "baud":2400})
    text = show(window, 0)
    for value in ("受信通番 seq=100", "全チャンネル共通番号", "直前の欠落 missed=2", "約80ms",
                  "取りこぼし回収 recovered=ON", "補助探索", "軟判定FEC: 4", "ブロック1: C0変更 1 / 合計変更 3",
                  "情報ビット変更数", "ビット誤り率とは別", "シンボル速度: 2400 baud"):
        assert value in text


@pytest.mark.parametrize("soft", [{"blocks":"not hex", "errors":[]},
                                  {"blocks":bytes(9).hex(), "errors":[[3, 1]]},
                                  {"blocks":bytes(9).hex(), "errors":[None]}])
def test_malformed_soft_fec_does_not_break_frame_selection(open_capture, soft):
    window = open_capture([voice(soft_fec=soft)], raw_csm="200000001")
    text = show(window, 0)
    assert "軟判定FEC: 記録の形式が不正" in text
    assert "CSM（局識別）= 200000001" in text and "■ SACCH" in text


def test_missing_fields_are_not_reported_as_zero_or_crc_failure(open_capture):
    window = open_capture([{"F":1, "rich":{"F":1,"M":3}, "sacch":{"userCode":7}}])
    text = show(window, 0)
    assert "D=未記録" in text and "parity=未記録" in text
    assert "CRC=未記録" in text and "CRC未記録。識別情報の検証不可" in text
    assert "音声・データを断定できません" in text
    assert "AMBE+2 音声" not in text


def test_data_without_tch_bits_and_idle_are_not_labelled_as_voice(open_capture):
    window = open_capture([voice(rich={"F":1,"M":4,"parityOK":True}),
                           voice(rich={"F":1,"M":5,"parityOK":True})])
    assert "非音声データ(M=4)" in show(window, 0)
    assert "AMBE+2 音声" not in show(window, 0)
    assert "アイドル(終話)" in show(window, 1)
    assert "IDLE" in window.framelist.get(1)


def test_recording_switch_does_not_retain_another_files_csm(open_capture):
    first = open_capture([voice()], raw_csm="200000001")
    second = open_capture([voice()], header={"freq_hz":351275000})
    assert "200000001" in show(first, 0)
    first._target = second._target
    first._refresh()
    assert "CSM（局識別）= 不明" in show(first, 0)
    assert "200000001" not in show(first, 0)


def test_old_raw_format_has_frequency_but_no_invented_csm(open_capture):
    window = open_capture([voice()], raw_csm="200000001", version=1)
    text = show(window, 0)
    assert "CSM（局識別）= 不明" in text
    assert "録音形式: T98RAW01" in text and "351.27500 MHz" in text


def test_header_csm_is_usable_without_a_raw_recording(open_capture):
    window = open_capture([voice()], header={"freq_hz":351275000, "csm":"200000002"})
    text = show(window, 0)
    assert "CSM（局識別）= 200000002" in text and "局別名: 局B" in text
    assert "DEBUGヘッダ（録音共通情報）" in text


def encoded_control(csm):
    from test_tch_nonvoice import encode_coded_tch
    bcd = "".join(f"{int(digit):04b}" for digit in csm)
    message = int(bcd + "0" * 44, 2).to_bytes(10, "big")
    return {**control(csm), "tch1_bits": encode_coded_tch(message), "tch2_bits": "0" * 144}




def test_csm_metadata_remains_visible_without_a_reconstructed_diagram(open_capture):
    window = open_capture([voice()], raw_csm="200000001")
    text = show(window, 0)
    assert "CSM（局識別）= 200000001" in text
    assert "rawヘッダ（録音共通情報）" in text
    assert tagged(window, "bit_csm") == []
    assert not hasattr(window, "csm_view")
    assert "byte 32〜47（ASCII保存。無線上のBCDとは別）" in text




def test_voice_frame_csm_information_points_to_the_control_frame_it_came_from(open_capture):
    window = open_capture([encoded_control("200000001"), voice()])
    text = show(window, 1)
    assert "CSM（局識別）= 200000001" in text
    assert "選択フレーム自身のCSMビットではなく" in text
    assert "参照フレーム #000" in text




def test_sacch_reference_bits_use_the_decoders_field_positions(open_capture):
    frame = voice(sacch={"F":1, "Wr":2, "msgType":0, "callStat":1, "userCode":7, "makerCode":3, "crcOK":True})
    window = open_capture([frame])
    text = show(window, 0)
    assert "000000111" in tagged(window, "bit_user")
    assert "0000011" in tagged(window, "bit_maker")
    assert "01" in tagged(window, "bit_call")
    assert "ユーザコード(UC): 000000111 ← 復号後bit 10〜18" in text
    assert "メーカ: 0000011 ← 復号後bit 19〜25" in text
    assert "SACCH復号後（記録値から再構成した参考図）" in text
    assert "専用bitではありません" in text


def test_frame_bar_ranges_match_the_protocol_layout(open_capture):
    from core.protocol.frame_layout import FRAME_STRUCTURE
    window = open_capture([voice()])
    window.attributes("-alpha", 0.0)
    window.deiconify()
    text = show(window, 0)
    labels = [window.bar.itemcget(item, "text") for item in window.bar.find_all() if window.bar.type(item) == "text"]
    start = 0
    for name, length in FRAME_STRUCTURE:
        assert f"{start}–{start + length - 1}\n{length}b" in labels
        assert f"{name:5s} フレームbit {start}〜{start + length - 1}" in text
        start += length
