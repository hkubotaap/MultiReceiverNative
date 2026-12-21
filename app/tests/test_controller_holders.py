# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's C++ SDR-holder search (controller_holders.exe) against core.pipeline.sdr_holders.find_holders on generated process tables,
and the live process table."""
import json
import os
from pathlib import Path
import random
import subprocess

import pytest

from core.pipeline import sdr_holders as holders

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_holders.exe", NATIVE / "build" / "controller_holders.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None or os.name != "nt", reason="controller_holders.exe is not built")


def native(request):
    result = subprocess.run([str(EXE)], input=json.dumps(request, ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=60)
    return json.loads(result.stdout.decode("utf-8"))


SCRIPTS = ["std_t98_30ch_multi_rf_backend.py", "std_t98_rf_server.py", "std_t98_channel_scope.py", "std_t98_record_iq.py", "std_t98_fsk4800_monitor.py",
           "std_t98_gui.py", "std_t98_multi_service_launcher.py", "std_t98_multi_protocol_service.py", "std_t98_multi_audio_service.py",
           "std_t98_multi_secret_service.py", "protocol_service_abc123.exe", "run_native_receiver.py", "other.py", "multireceiver_launcher.exe",
           "controller_native.exe", "multireceiver_native.exe", "native_controller.py", "audio_service_native.exe", "secret_service_native.exe"]
NAMES = ["python.exe", "SDRSharp.exe", "sdrpp", "Gqrx", "rtl_fm.exe", "notepad.exe", "dump1090", "HackRF_Sweep.exe", "explorer.exe", "ünï.exe"]
ARGS = ["", " --rf-remote 1.2.3.4", " --replay x.cf32", " --band 351", ' "D:\\x y\\file.cf32"', " --config C:\\p.toml"]


def random_table(rng):
    count = rng.randrange(1, 22)
    processes = []
    for pid in range(1, count + 1):
        script = rng.choice(SCRIPTS)
        style = rng.choice(["{}", '"C:\\Python\\python.exe" "D:\\app\\{}"', "python {}", "D:\\app\\{}", "C:/x/{}", "{}x", "Python.exe D:\\a\\{}"])
        cmdline = style.format(script) + rng.choice(ARGS)
        ppid = rng.choice([0, 0, pid, *([rng.randrange(1, pid)] * 4 if pid > 1 else [])])   # a parent started earlier: no cycles
        created = rng.choice([0.0, 1000.0 + pid, 1000.0 + rng.randrange(0, 30), 1000.0 + pid * 0.4])
        processes.append(dict(pid=pid, ppid=ppid, name=rng.choice(NAMES), cmdline=cmdline, created=created))
    return processes


def as_rows(found):
    return [dict(root=h.root.pid, members=[m.pid for m in h.members], label=h.label, detail=h.detail, external=h.external) for h in found]


def test_generated_process_tables_give_the_same_holders():
    rng = random.Random(81)
    with_holders = 0
    for _ in range(500):
        table = random_table(rng)
        own = rng.choice([1, len(table), 99, rng.randrange(1, len(table) + 1)])
        want = as_rows(holders.find_holders([holders.Proc(p["pid"], p["ppid"], p["name"], p["cmdline"], p["created"]) for p in table], own))
        got = native(dict(processes=table, own_pid=own))
        assert got["ok"] and got["holders"] == want, (table, own, got, want)
        with_holders += bool(want)
    assert with_holders > 100


def test_the_live_table_has_this_process_with_its_command_line():
    reply = native(dict(live=True))
    own = next(p for p in reply["processes"] if p["pid"] == os.getpid())
    assert own["ppid"] == os.getppid() and own["name"].lower().startswith("python") and "pytest" in own["cmdline"].lower() or "pytest" in " ".join(os.sys.argv).lower()
    assert own["created"] > 1e9


def test_generated_process_tables_give_the_same_native_instances():
    rng = random.Random(83)
    with_instances = 0
    for _ in range(500):
        table = random_table(rng)
        own = rng.choice([1, len(table), 99, rng.randrange(1, len(table) + 1)])
        want = as_rows(holders.find_native_instances([holders.Proc(p["pid"], p["ppid"], p["name"], p["cmdline"], p["created"]) for p in table], own))
        got = native(dict(processes=table, own_pid=own, native=True))
        assert got["ok"] and got["holders"] == want, (table, own, got, want)
        with_instances += bool(want)
    assert with_instances > 100
