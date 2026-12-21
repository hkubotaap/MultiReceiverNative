# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""記録確認ツールの常駐: 起動済みなら表示だけ、×で隠す、受信画面と一緒に裏で起動する。"""
import os
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.audio import tool_instance
from test_native_controller import make_controller


def test_show_request_reaches_a_running_tool(tmp_path):
    server = tool_instance.InstanceServer(tmp_path)
    seen = []

    def gui():
        while not seen:
            for target, handled in server.take():
                seen.append(target)
                handled.set()

    thread = threading.Thread(target=gui, daemon=True)
    thread.start()
    try:
        assert tool_instance.running(tmp_path)
        assert tool_instance.send_show(tmp_path) is True
        assert seen == [None]
        seen.clear()
        threading.Thread(target=gui, daemon=True).start()
        assert tool_instance.send_open(tmp_path, tmp_path / 'a.t98raw') is True
        assert seen == [str(tmp_path / 'a.t98raw')]
    finally:
        server.close()
    assert not tool_instance.running(tmp_path) and tool_instance.send_show(tmp_path) is False


def test_process_alive():
    assert tool_instance.process_alive(os.getpid())
    assert not tool_instance.process_alive(2 ** 22 + 12345)


def _controller(tmp_path, monkeypatch):
    c = make_controller(tmp_path, mock=True)
    c.mock = False
    launched = []
    monkeypatch.setattr('subprocess.Popen', lambda *a, **kw: launched.append(a[0]) or SimpleNamespace(poll=lambda: None))
    monkeypatch.delenv('STD_T98_NO_RESIDENT_TOOL', raising=False)
    monkeypatch.setenv('STD_T98_KEYTOOL_NATIVE', '0')  # These compatibility tests assert Python argv explicitly.
    return c, launched


def test_button_shows_the_resident_tool_without_starting_another(tmp_path, monkeypatch):
    c, launched = _controller(tmp_path, monkeypatch)
    monkeypatch.setattr('core.audio.tool_instance.send_show', lambda folder: True)
    c._apply(dict(action='key_tool'))
    assert launched == [] and '開きました' in c.message


def test_button_starts_a_resident_tool_when_none_runs_and_does_not_double_start(tmp_path, monkeypatch):
    c, launched = _controller(tmp_path, monkeypatch)
    monkeypatch.setattr('core.audio.tool_instance.send_show', lambda folder: False)
    c._apply(dict(action='key_tool'))
    (args,) = launched
    assert args[1].endswith('key_tool.py') and '--resident' in args and '--background' not in args
    assert args[args.index('--parent-pid') + 1] == str(os.getpid())
    c._apply(dict(action='key_tool'))                    # still starting: no second process
    assert len(launched) == 1 and '起動しています' in c.message


def test_frame_anatomy_is_its_own_process_each_time(tmp_path, monkeypatch):
    c, launched = _controller(tmp_path, monkeypatch)
    monkeypatch.setattr('core.audio.tool_instance.send_show', lambda folder: True)
    c._apply(dict(action='key_tool', frame_anatomy=True))
    c._apply(dict(action='key_tool', frame_anatomy=True))
    assert len(launched) == 2 and all(a[2] == '--frame-anatomy' for a in launched)


@pytest.mark.skipif(os.name != 'nt' or not (Path(__file__).resolve().parents[2] / 'native_ui/bin/recording_tool_native.exe').is_file(), reason='native tool is not built')
def test_frame_anatomy_prefers_the_native_executable(tmp_path, monkeypatch):
    c, launched = _controller(tmp_path, monkeypatch)
    monkeypatch.delenv('STD_T98_KEYTOOL_NATIVE', raising=False)
    c._apply(dict(action='key_tool', frame_anatomy=True))
    assert len(launched) == 1
    assert launched[0][0].endswith('recording_tool_native.exe')
    assert launched[0][1:] == ['--frame-anatomy']


def test_background_start_follows_the_receiver_and_is_skipped_when_not_wanted(tmp_path, monkeypatch):
    c, launched = _controller(tmp_path, monkeypatch)
    monkeypatch.setattr('core.audio.tool_instance.running', lambda folder: False)
    assert c.start_background_key_tool() is True
    (args,) = launched
    assert '--background' in args and args[args.index('--parent-pid') + 1] == str(os.getpid())
    assert c.start_background_key_tool() is False        # already coming up
    c2, launched2 = _controller(tmp_path / 'b', monkeypatch) if (tmp_path / 'b').mkdir() is None else (None, None)
    monkeypatch.setattr('core.audio.tool_instance.running', lambda folder: True)
    assert c2.start_background_key_tool() is False and launched2 == []   # one already runs
    monkeypatch.setattr('core.audio.tool_instance.running', lambda folder: False)
    monkeypatch.setenv('STD_T98_NO_RESIDENT_TOOL', '1')
    assert c2.start_background_key_tool() is False
    monkeypatch.delenv('STD_T98_NO_RESIDENT_TOOL')
    c2.mock = True
    assert c2.start_background_key_tool() is False       # the demo never touches real recordings


def test_closing_a_resident_tool_hides_it_instead_of_quitting():
    key_tool = pytest.importorskip('key_tool')
    calls = []
    fake = SimpleNamespace(resident=True, hide_to_background=lambda: calls.append('hide'))
    key_tool.KeyTool._on_close(fake)
    assert calls == ['hide']
    plain = SimpleNamespace(resident=False, hide_to_background=lambda: calls.append('hide'))
    with pytest.raises(AttributeError):                  # a normal tool goes on to the real shutdown
        key_tool.KeyTool._on_close(plain)
    assert calls == ['hide']
