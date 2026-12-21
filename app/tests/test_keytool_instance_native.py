# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's recording_tool_native.exe as a resident tool: the instance file and port the receiver's senders use (core.audio.tool_instance.send_show / send_open),
hiding on close, and ending with its parent."""
import ctypes
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "recording_tool_native.exe", NATIVE / "build" / "recording_tool_native.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None or os.name != "nt", reason="recording_tool_native.exe is not built")
sys.path.insert(0, str(APP))

from core.audio import tool_instance  # noqa: E402

user32 = ctypes.windll.user32
TITLE = "記録確認ツール"


def window_of(pid):
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def visit(hwnd, _):
        owner = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid:
            length = user32.GetWindowTextLengthW(hwnd)
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            if buffer.value == TITLE:
                found.append(hwnd)
        return True
    user32.EnumWindows(visit, 0)
    return found[0] if found else None


def wait_for(check, seconds=15):
    end = time.time() + seconds
    while time.time() < end:
        value = check()
        if value:
            return value
        time.sleep(0.1)
    return None


def recording_tree(tmp_path):
    root = APP.parent / "data" / "raw"
    for path in sorted(root.glob("2026-12-1*/*.t98raw"), reverse=True):
        if path.stat().st_size < 52 + 36 * 60 and not path.name.endswith(("_ralcwi.t98raw", "_tokuder.t98raw")):
            target = tmp_path / "data" / "raw" / path.parent.name
            target.mkdir(parents=True)
            shutil.copy2(path, target / path.name)
            return tmp_path / "data", target / path.name
    pytest.skip("no short recording in data/raw")


def test_a_resident_tool_is_shown_hidden_and_given_recordings(tmp_path):
    data, recording = recording_tree(tmp_path)
    process = subprocess.Popen([str(EXE), "--data-dir", str(data), "--background", "--parent-pid", str(os.getpid())])
    try:
        info_path = data / "key_tool_instance.json"
        assert wait_for(info_path.is_file), "the instance file was not written"
        info = json.loads(info_path.read_text(encoding="utf-8"))
        assert info["pid"] == process.pid and info["port"] > 0 and len(info["token"]) == 32
        assert tool_instance.running(str(data))
        hwnd = wait_for(lambda: window_of(process.pid))
        assert hwnd and not user32.IsWindowVisible(hwnd), "a background tool starts hidden"
        assert tool_instance.send_show(str(data)) is True
        assert wait_for(lambda: user32.IsWindowVisible(hwnd))
        user32.PostMessageW(hwnd, 0x0010, 0, 0)   # WM_CLOSE: a resident tool hides
        assert wait_for(lambda: not user32.IsWindowVisible(hwnd))
        assert process.poll() is None
        assert tool_instance.send_open(str(data), str(recording)) is True
        assert wait_for(lambda: user32.IsWindowVisible(hwnd))
        # a wrong token is refused
        import socket
        with socket.create_connection(("127.0.0.1", info["port"]), timeout=2) as connection:
            connection.sendall(b'{"token": "x", "show": true}\n')
            assert connection.makefile("rb").readline().strip() == b"denied"
    finally:
        process.kill()
        process.wait()


def test_the_tool_ends_with_its_parent(tmp_path):
    data, _ = recording_tree(tmp_path)
    parent = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    process = subprocess.Popen([str(EXE), "--data-dir", str(data), "--background", "--parent-pid", str(parent.pid)])
    try:
        assert wait_for((data / "key_tool_instance.json").is_file)
        parent.kill()
        parent.wait()
        assert wait_for(lambda: process.poll() is not None, 12) is not None, "the tool kept running after its parent ended"
        assert not (data / "key_tool_instance.json").exists(), "the instance file was left behind"
    finally:
        if process.poll() is None:
            process.kill()
        parent.kill()
