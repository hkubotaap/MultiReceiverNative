# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Full receiver -> IPC -> recording -> debugger preservation and display."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import numpy as np
import pytest

from core.audio.recordings import CallRecording
from core.protocol.dewhiten import dewhiten
from core.protocol.frame_layout import (encode_soft_symbols, parse_frame_symbols,
                                        symbols_to_binary_string)
from ipc.message_schema import FramePacket, VoiceBurstPacket, FRAME_FLAG_SOFT_SYMBOLS
from std_t98_multi_protocol_service import _voice_burst
from test_key_tool_anatomy import open_capture, show, voice
from test_key_tool_region_dump import full_frame


@pytest.mark.parametrize("soft", [False, True])
def test_original_bits_survive_protocol_ipc_recording_and_all_region_views(tmp_path, open_capture, soft):
    symbols = np.resize(np.array([-3, -1, 1, 3], dtype=np.int8), 192)
    fields = parse_frame_symbols(dewhiten(symbols))
    packet = FramePacket(7, 0, 4, FRAME_FLAG_SOFT_SYMBOLS if soft else 0,
                         encode_soft_symbols(symbols) if soft else symbols, 0)
    burst = _voice_burst(packet, 4, fields, None, {"Parity_OK": True, "M": 3},
                         {"CRC_OK": True, "CallStat": 0}, "200000001", 0, 1)
    burst = VoiceBurstPacket.decode(burst.encode())
    now = time.time()
    recording = CallRecording(tmp_path, burst, 351275000, now, record_frame_bits=True)
    recording.write(burst, np.zeros(640, dtype=np.int16), now)
    recording.close()
    rows = [json.loads(line) for line in recording.edu_path.read_text(encoding="utf-8").splitlines()]
    frame = next(row for row in rows if row.get("type") == "frame")
    window = open_capture([frame])
    show(window, 0)
    expected_rx = symbols_to_binary_string(symbols)
    expected_dw = "".join(fields.values())
    assert window._saved_frame_bits(0, "frame_rx_hex") == expected_rx
    assert window._saved_frame_bits(0, "frame_dw_hex") == expected_dw
    assert expected_rx[:20] == expected_dw[:20]
    assert expected_rx[20:] != expected_dw[20:]
    overview = window.detail.get("1.0", "end")
    assert all(fields[name] in overview for name in ("SW", "RICH", "SACCH"))
    for name, _length, _colour in window.LAYOUT:
        start, end = window._region_bounds(name)
        assert window._section_bits(0, name) == fields[name]
        window._dump_stage = "rx"
        window._select_region(name)
        assert window._visible_dump_bits == expected_rx[start:end + 1]
        assert "復調直後" in window.dump_stage.get()
        assert "復調直後の硬判定384bit" in window.dump.get("1.0", "end")
        window.dump_stage.set("デホワイトニング後（解析用）")
        window._change_dump_stage()
        assert window._visible_dump_bits == fields[name]


def test_sw_shares_a_byte_with_rich_and_copy_preserves_exact_twenty_bits(open_capture):
    window = open_capture([full_frame()])
    show(window, 0)
    window._select_region("SW")
    dump = window.dump.get("1.0", "end")
    assert "BIN  11110000 11110000 1111" in dump
    assert "HEX  F0F0F" in dump
    assert "0x02  FC   11111100" in dump
    sw_ranges = window.dump.tag_ranges("wire_SW")
    rich_ranges = window.dump.tag_ranges("wire_RICH")
    assert any("1111" in window.dump.get(a, b) for a, b in zip(sw_ranges[::2], sw_ranges[1::2]))
    assert any("1100" in window.dump.get(a, b) for a, b in zip(rich_ranges[::2], rich_ranges[1::2]))
    window._copy_dump()
    assert window.clipboard_get() == "11110000111100001111"
    window._copy_dump(True)
    assert window.clipboard_get() == "F0F0F"
    assert str(window.dump.cget("state")) == "disabled"  # selectable, but not editable


@pytest.mark.parametrize("value", ["0" * 95, "G" * 96, "?" * 96, None, 123])
def test_invalid_saved_originals_do_not_generate_received_bits(open_capture, value):
    window = open_capture([voice(frame_rx_hex=value, frame_dw_hex=value)])
    show(window, 0)
    window._select_region("SW")
    assert window._visible_dump_bits == ""
    assert "元のバイナリは、この記録には保存されていません" in window.dump.get("1.0", "end")
    assert "??" not in window.dump.get("1.0", "end")
    assert str(window.copy_hex.cget("state")) == "disabled"


def test_dump_is_visible_before_explanations_on_a_small_window(open_capture):
    window = open_capture([full_frame()])
    window.attributes("-alpha", 0.0)
    window.geometry("1040x680")
    window.deiconify()
    show(window, 0)
    window._select_region("SW")
    window.update()
    assert window.dump.dlineinfo("2.0") is not None  # BIN is immediately visible
    assert window.dump.dlineinfo("11.0") is not None  # last SW byte fits without scrolling
    assert window.detail.winfo_height() > 130
    assert window.dump_host.winfo_rooty() < window.detail.winfo_rooty()
    window._show_full_frame()
    window.update()
    assert not window.dump.winfo_ismapped()


def test_recording_rejects_malformed_full_frame_metadata(tmp_path):
    from test_voice_playback import packet
    now = time.time()
    burst = packet(frame_rx_hex="z" * 96, frame_dw_hex="0" * 95)
    recording = CallRecording(tmp_path, burst, 351275000, now, record_frame_bits=True)
    recording.write(burst, np.zeros(640, dtype=np.int16), now)
    recording.close()
    frame = json.loads(recording.edu_path.read_text(encoding="utf-8").splitlines()[-1])
    assert "frame_rx_hex" not in frame and "frame_dw_hex" not in frame


def test_original_only_capture_keeps_sw_and_does_not_decode_whitened_rich(open_capture):
    window = open_capture([voice(frame_rx_hex="ff" * 48)])
    show(window, 0)
    window._select_region("SW")
    assert window._section_bits(0, "SW") == "1" * 20
    assert "SW値: 0xFFFFF" in window.detail.get("1.0", "end")
    window._select_region("RICH")
    assert window._visible_dump_bits == "1" * 16
    assert window._section_bits(0, "RICH") == ""
    assert "解析用ビット（デホワイトニング後）は未記録" in window.detail.get("1.0", "end")
    assert "再解析パリティ:" not in window.detail.get("1.0", "end")


def test_switching_capture_hides_the_previous_original_dump(open_capture):
    first = open_capture([full_frame()])
    second = open_capture([voice()])
    show(first, 0)
    first._select_region("SW")
    first._refresh()
    first.filelist.selection_clear(0, "end")
    first.filelist.selection_set(0)  # newest recording created by second
    first._on_file(None)
    assert first._selected_region is None
    assert str(first.dump_host) not in first.pages.panes()
    assert first._visible_dump_bits == ""
    show(first, 0)
    first._select_region("SW")
    assert "元のバイナリは、この記録には保存されていません" in first.dump.get("1.0", "end")


def test_frame_anatomy_command_line_loads_the_receiver_recording(tmp_path):
    from test_voice_playback import packet
    now = time.time()
    burst = packet(frame_rx_hex="aa" * 48, frame_dw_hex="bb" * 48)
    recording = CallRecording(tmp_path, burst, 351275000, now, record_frame_bits=True)
    recording.write(burst, np.zeros(640, np.int16), now)
    recording.close()
    # Check the actual command-line entry in a separate Tcl process. No RF or
    # audio device is opened, and the real dialog stays transparent.
    script = """
import runpy, sys, tkinter as tk
def inspect(root):
    window, = root.winfo_children()
    window.attributes('-alpha', 0.0)
    root.update()
    assert not root.winfo_viewable() and window.winfo_viewable()
    assert 'フレーム解剖' in window.title()
    assert window.filelist.size() == 1
    window.filelist.selection_set(0)
    window._on_file(None)
    window.framelist.selection_set(0)
    window._on_frame(None)
    for name, length in [('SW', 20), ('RICH', 16), ('SACCH', 60)]:
        window._select_region(name)
        assert window._visible_dump_bits == ('10' * 192)[:length]
        assert 'HEX' in window.dump.get('1.0', 'end')
        assert window._section_bits(0, name) == ('1011' * 96)[:length]
    root.destroy()
    print('FRAME_ANALYSIS_OK')
tk.Tk.mainloop = inspect
path = sys.argv[1]
sys.argv = [path, '--frame-anatomy']
runpy.run_path(path, run_name='__main__')
"""
    entry = Path(__file__).parents[1] / "key_tool.py"
    environment = dict(os.environ, STD_T98_DATA_DIR=str(tmp_path))
    result = subprocess.run([sys.executable, "-B", "-c", script, str(entry)],
                            env=environment, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert "FRAME_ANALYSIS_OK" in result.stdout
