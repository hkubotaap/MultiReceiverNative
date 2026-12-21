# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
from core.pipeline.sdr_holders import Proc, find_holders, find_native_instances

PY = r"C:\radioconda\pythonw.exe"
APP = r"D:\t98\app"


def proc(pid, ppid, script=None, args="", name="pythonw.exe", created=100.0):
    cmdline = f'{PY} {APP}\\{script} {args}'.strip() if script else name
    return Proc(pid, ppid, name, cmdline, created)


def table():
    return [
        proc(1, 0, name="explorer.exe", created=1),
        # Old receiver window with a local backend and its services.
        proc(10, 1, "std_t98_gui.py", created=50),
        proc(11, 10, "std_t98_multi_protocol_service.py", created=51),
        proc(12, 10, "std_t98_multi_audio_service.py", created=51),
        proc(13, 10, "std_t98_30ch_multi_rf_backend.py", "--config hackrf.toml --squelch -40", created=52),
        # A client-mode window: its backend only reads IQ over IP.
        proc(20, 1, "std_t98_gui.py", created=60),
        proc(21, 20, "std_t98_30ch_multi_rf_backend.py", "--rf-remote 192.168.0.222 --rf-port 9850", created=61),
        # This window (and the cmd.exe of run_gui.bat that started it).
        proc(30, 1, name="cmd.exe", created=70),
        proc(31, 30, "std_t98_gui.py", created=71),
        # External SDR software.
        proc(40, 1, name="SDRSharp.exe", created=80),
        # Backend left behind after its window crashed.
        proc(50, 999, "std_t98_rf_server.py", "--rf-listen 0.0.0.0", created=90),
    ]


def test_groups_and_filters():
    holders = find_holders(table(), own_pid=31)
    summary = [(h.root.pid, h.label, h.external, sorted(m.pid for m in h.members)) for h in holders]
    assert summary == [
        (10, "STD-T98 Multi Receiver", False, [10, 11, 12, 13]),
        (50, "RFデータ配信サーバ", False, [50]),
        (40, "SDR#", True, [40]),
    ]


def test_own_stack_is_never_offered():
    processes = table() + [proc(32, 31, "std_t98_30ch_multi_rf_backend.py", "--config x.toml", created=72)]
    assert 31 not in {h.root.pid for h in find_holders(processes, own_pid=31)}
    assert 32 not in {m.pid for h in find_holders(processes, own_pid=31) for m in h.members}


def test_replay_and_remote_do_not_hold_the_radio():
    processes = [proc(5, 1, "std_t98_30ch_multi_rf_backend.py", "--replay a.cf32"),
                 proc(6, 1, "std_t98_rf_server.py", "--replay a.cf32 --rf-iq-format frames"),
                 proc(7, 1, "std_t98_30ch_multi_rf_backend.py", "--rf-remote 10.0.0.1")]
    assert find_holders(processes, own_pid=99) == []


def test_orphaned_backend_takes_its_left_behind_services():
    # The window (PID 300) is gone; its backend and services keep running.
    processes = [proc(301, 300, "std_t98_30ch_multi_rf_backend.py", "--config rtl-sdr.toml", created=52),
                 proc(302, 300, "std_t98_multi_secret_service.py", "--headless", created=51),
                 proc(303, 300, name="notepad.exe", created=51)]
    holders = find_holders(processes, own_pid=99)
    assert [(h.root.pid, sorted(m.pid for m in h.members)) for h in holders] == [(301, [301, 302])]
    assert "終了したウィンドウの残り" in holders[0].detail


def test_recycled_parent_pid_is_not_treated_as_the_stack():
    # PID 10 now belongs to a newer, unrelated GUI started after the backend.
    processes = [proc(10, 1, "std_t98_gui.py", created=500),
                 proc(13, 10, "std_t98_30ch_multi_rf_backend.py", "--config a.toml", created=52)]
    holders = find_holders(processes, own_pid=99)
    assert [(h.root.pid, [m.pid for m in h.members]) for h in holders] == [(13, [13])]


def native_table():
    return [
        proc(1, 0, name="explorer.exe", created=1),
        # An earlier MultiReceiver Native: launcher, controller, window and the stack under the controller.
        proc(10, 1, "tools/run_native_receiver.py", created=50),
        proc(11, 10, "tools/native_controller.py", "--ready-file x", created=51),
        proc(12, 10, name="multireceiver_native.exe", created=51),
        proc(13, 11, "std_t98_30ch_multi_rf_backend.py", "--config hackrf.toml", created=52),
        # This launcher and its own controller.
        proc(30, 1, "tools/run_native_receiver.py", created=70),
        proc(31, 30, "tools/native_controller.py", "--ready-file y", created=71),
        # A controller whose launcher is gone.
        proc(40, 999, "tools/native_controller.py", "--ready-file z", created=60),
        # A recording tool is not a receiver.
        proc(50, 1, "key_tool.py", created=80),
    ]


def test_finds_only_the_other_native_instances():
    found = find_native_instances(native_table(), own_pid=30)
    assert [(h.root.pid, sorted(m.pid for m in h.members)) for h in found] == [
        (10, [10, 11, 12, 13]),
        (40, [40]),
    ]
    assert find_native_instances([p for p in native_table() if p.pid >= 30 and p.pid < 40], own_pid=30) == []


def test_a_started_child_never_counts_as_another_instance():
    assert find_native_instances(native_table(), own_pid=11) != []
    assert all(h.root.pid not in (30, 31) for h in find_native_instances(native_table(), own_pid=31))
