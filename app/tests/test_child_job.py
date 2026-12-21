# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Job Objects are Windows-only")

PARENT = r'''
import subprocess, sys, time
sys.path.insert(0, sys.argv[1])
from core.pipeline import child_job
folder = sys.argv[2]
service = subprocess.Popen([sys.executable, "-c",
    "import subprocess, sys, time\n"
    "worker = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
    "open(sys.argv[1], 'w').write(str(worker.pid))\n"
    "time.sleep(60)\n", folder + "/worker"])
assert child_job.assign(service)
# Not assigned: stands in for an RF server this receiver only connects to.
outsider = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
open(folder + "/pids", "w").write(f"{service.pid} {outsider.pid}")
time.sleep(60)
'''


def alive(pid):
    import ctypes
    kernel = ctypes.windll.kernel32
    handle = kernel.OpenProcess(0x1000, False, pid)        # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    code = ctypes.c_ulong()
    kernel.GetExitCodeProcess(handle, ctypes.byref(code))
    kernel.CloseHandle(handle)
    return code.value == 259                               # STILL_ACTIVE


def wait_for(path, timeout=20):
    deadline = time.monotonic() + timeout
    while not (path.exists() and path.read_text()):
        assert time.monotonic() < deadline, f"{path.name} was not written"
        time.sleep(0.05)
    return path.read_text()


def test_killing_the_parent_ends_assigned_services_and_their_children_only(tmp_path):
    parent = subprocess.Popen([sys.executable, "-c", PARENT, str(APP), str(tmp_path)])
    outsider = None
    try:
        service, outsider = map(int, wait_for(tmp_path / "pids").split())
        worker = int(wait_for(tmp_path / "worker"))
        assert alive(service) and alive(worker) and alive(outsider)
        parent.kill()                                      # like ending it in Task Manager
        parent.wait()
        deadline = time.monotonic() + 10
        while (alive(service) or alive(worker)) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert not alive(service) and not alive(worker)
        assert alive(outsider)
    finally:
        if parent.poll() is None:
            parent.kill()
        if outsider is not None and alive(outsider):
            subprocess.run(["taskkill", "/PID", str(outsider), "/F"], capture_output=True)
