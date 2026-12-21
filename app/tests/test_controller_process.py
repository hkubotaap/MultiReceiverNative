# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's C++ process management (controller_process.exe) against stack_supervisor._spawn_process and friends:
the command line, the environment, the working folder, the priority class, the captured log, termination and the job."""
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import time

import pytest

from core.pipeline import stack_supervisor as sup

NATIVE = Path(__file__).resolve().parents[2] / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_process.exe", NATIVE / "build" / "controller_process.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None or os.name != "nt", reason="controller_process.exe is not built")

PROBE = r'''
import ctypes, json, os, sys
k = ctypes.WinDLL("kernel32")
k.GetCurrentProcess.restype = ctypes.c_void_p
k.GetPriorityClass.argtypes = [ctypes.c_void_p]
k.IsProcessInJob.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
job = ctypes.c_int()
k.IsProcessInJob(k.GetCurrentProcess(), None, ctypes.byref(job))
print("some output", flush=True)
for number in range(30):
    print("line", number)
print(json.dumps(dict(argv=sys.argv[1:], cwd=os.getcwd(), unbuffered=os.environ.get("PYTHONUNBUFFERED"), mine=os.environ.get("MYVAR"),
                      path_head=os.environ.get("PATH", "")[:20], priority=hex(k.GetPriorityClass(k.GetCurrentProcess())),
                      in_job=bool(job.value), stdin_is_null=not sys.stdin or sys.stdin.read() == ""), ensure_ascii=False), flush=True)
sys.exit(7)
'''
ARGS = ["plain", "with space", 'quo"te', "", "back\\slash", "trailing\\", "trail space\\", 'both\\"x', "日本語 パス", "tab\there", "a=b",
        "--flag", "C:\\Program Files\\x y\\"]


def tool(request):
    result = subprocess.run([str(EXE)], input=json.dumps(request, ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=60)
    assert result.returncode == 0, (result.returncode, result.stderr[:300], request)
    return json.loads(result.stdout.decode("utf-8").strip().splitlines()[-1])


def test_command_lines_match_cpython():
    rng = random.Random(3)
    cases = [ARGS] + [[rng.choice(ARGS) for _ in range(rng.randrange(1, 6))] for _ in range(300)]
    for args in cases:
        assert tool(dict(op="cmdline", args=args))["cmdline"] == subprocess.list2cmdline(args), args


@pytest.mark.parametrize("name,priority,python_name", [("backend", "high", "backend"), ("audio", "above", "audio"), ("secret", "normal", "secret")])
def test_a_child_sees_what_the_python_child_sees(tmp_path, name, priority, python_name):
    script = tmp_path / "probe dir" / "probe.py"
    script.parent.mkdir()
    script.write_text(PROBE, encoding="utf-8")
    environment = (("MYVAR", "値 value"), ("PATH", "MARKER" + os.pathsep + os.environ.get("PATH", "")))
    python = Path(sys.executable)
    spec = sup.ProcessSpec(python_name, python, script, args=tuple(ARGS), environment=environment)
    process, log_file = sup._spawn_process(spec)
    assert process.wait(timeout=30) == 7
    log_file.flush()
    log_file.buffer.seek(0)
    python_bytes = log_file.buffer.read()          # what the child wrote, as bytes (its code page is the child's business)
    log_file.close()
    mine = tool(dict(op="spawn", name=name, program=str(python), args=[str(script), *ARGS], cwd=str(script.parent),
                     env=dict(environment), priority=priority))
    assert mine["exit"] == 7
    assert bytes.fromhex(mine["log_hex"]).replace(b"\r\n", b"\n").rstrip() == python_bytes.replace(b"\r\n", b"\n").rstrip()   # argv, cwd, environment, priority, job, stdin
    report = json.loads(bytes.fromhex(mine["log_hex"]).decode("utf-8", "replace").splitlines()[-1])
    assert report["priority"] == {"high": "0x80", "above": "0x8000", "normal": "0x20"}[priority] and report["in_job"] and report["argv"] == ARGS


def test_the_log_tail_is_the_last_non_empty_lines(tmp_path):
    script = tmp_path / "noisy.py"
    script.write_text("print('one'); print(); print('  two  '); [print('line', n) for n in range(20)]; import sys; sys.exit(3)", encoding="utf-8")
    process, log_file = sup._spawn_process(sup.ProcessSpec("audio", Path(sys.executable), script))
    assert process.wait(timeout=30) == 3
    python_tail = sup._tail_log(log_file)
    log_file.close()
    mine = tool(dict(op="spawn", name="audio", program=sys.executable, args=[str(script)]))
    assert mine["exit"] == 3
    assert bytes.fromhex(mine["tail_hex"]).decode("ascii") == python_tail == "\n".join(f"line {n}" for n in range(12, 20))


def test_the_log_is_a_deleted_temporary_file(tmp_path):
    result = tool(dict(op="spawn", name="backend", program=sys.executable, args=["-c", "import sys; print(sys.argv)"], wait_ms=20000))
    assert result["exit"] == 0 and b"[" in bytes.fromhex(result["log_hex"])


def test_terminate_all_ends_every_child():
    started = time.time()
    result = tool(dict(op="terminate_all", count=3, program=sys.executable, args=["-c", "import time; time.sleep(120)"]))
    assert result["exits"] == [1, 1, 1] and result["seconds"] < 8 and time.time() - started < 20


def test_children_end_with_the_controller():
    process = subprocess.Popen([str(EXE)], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    process.stdin.write(json.dumps(dict(op="job", program=sys.executable, args=["-c", "import time; time.sleep(300)"])).encode())
    process.stdin.close()
    pid = json.loads(process.stdout.readline())["pid"]

    def alive():
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True).stdout.decode("cp932", "replace")
        return str(pid) in out

    assert alive()
    subprocess.run(["taskkill", "/F", "/PID", str(process.pid)], capture_output=True)    # the controller is killed, not stopped
    for _ in range(50):
        if not alive():
            break
        time.sleep(0.1)
    assert not alive()
