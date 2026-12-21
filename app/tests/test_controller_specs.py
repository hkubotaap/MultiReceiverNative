# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's C++ stack plan (controller_specs.exe) against StackSupervisor.resolve() / start() of the Python supervisor:
the same processes, programs, arguments and environments for every receive mode."""
import json
from pathlib import Path
import os
import re
import subprocess
import sys

import pytest

from core.pipeline import stack_supervisor as sup

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_specs.exe", NATIVE / "build" / "controller_specs.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None or os.name != "nt", reason="controller_specs.exe is not built")
PYTHON = r"D:\ai\DCR_Receiver\python\python.exe"       # the bundled interpreter: it passes the import checks the services need
pytest.importorskip("sounddevice")


class _Stub:
    def __init__(self, *args, **kwargs):
        pass

    def close(self):
        pass


def python_plan(monkeypatch, options, marker):
    """The Python supervisor's specs after resolve() and the spec edits of start() (no process is started)."""
    monkeypatch.setattr(sup, "UdsSeqpacketReceiver", _Stub)
    monkeypatch.setattr(sup, "UdsSeqpacketServer", _Stub)
    monkeypatch.setattr(sup, "rf_program_path", lambda root: None)
    monkeypatch.setattr(sup.StackSupervisor, "_start_housekeeping", lambda self: None)
    monkeypatch.setattr(sup, "_write_pid_file", lambda processes: None)

    class Fake:
        pid = 1

        def poll(self):
            return None

    monkeypatch.setattr(sup, "_spawn_process", lambda spec, **kw: (Fake(), None))
    supervisor = sup.StackSupervisor(
        APP, services_only=options.get("services_only", False), backend_args=options.get("backend_args", ()),
        service_python=PYTHON, backend_python=PYTHON, no_secret=options.get("no_secret", False),
        audio_args=options.get("audio_args", ()), rf_mode=options.get("rf_mode", "local"), rf_token=options.get("rf_token", ""))
    supervisor.resolve()
    import tempfile
    monkeypatch.setattr(tempfile, "TemporaryDirectory", lambda prefix="": type("D", (), {"name": str(Path(marker).parent), "cleanup": lambda s: None})())
    supervisor.start()
    return dict(
        processes=[dict(name=s.name, python_executable=str(s.python_executable), script=str(s.script_path), args=list(s.args),
                        environment=[list(item) for item in s.environment], native=s.native) for s in supervisor.process_specs],
        status_socket=supervisor.status_socket_path, control_socket=supervisor.control_socket_path or "",
        include_secret=supervisor.include_secret, rf_ipc_environment=dict(supervisor._rf_ipc_environment))


def native_plan(options, marker, environment=None):
    request = dict(options=dict(repo_root=str(APP), service_python=PYTHON, backend_python=PYTHON, **options), marker=marker)
    env = dict(os.environ, **(environment or {}))
    result = subprocess.run([str(EXE)], input=json.dumps(request, ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=120, env=env)
    return json.loads(result.stdout.decode("utf-8").strip().splitlines()[-1])


def normalized(plan):
    """Free ports differ between two runs: replace each by a number in order of appearance."""
    text = json.dumps(plan, sort_keys=True, ensure_ascii=False)
    ports = {}
    return re.sub(r"127\.0\.0\.1:(\d+)", lambda m: "127.0.0.1:P" + str(ports.setdefault(m.group(1), len(ports))), text)


OPTIONS = [
    dict(),
    dict(services_only=True),
    dict(no_secret=True),
    dict(backend_args=["--config", r"D:\ai\DCR_Receiver\config\profiles\rtl-sdr.toml", "--band", "351", "--gain", "0.0", "--squelch", "-100.0"]),
    dict(backend_args=["--dqpsk-rtcm", "--dqpsk-frequencies", "351.200", "--dqpsk-dir", r"D:\data\dqpsk"], audio_args=["--record-dir", r"D:\data"]),
    dict(backend_args=["--band", "日本語\"quote\\", "tab\there", "\x7f", "😀 emoji"], audio_args=["--audio-settings", r"C:\x y\a.json", "--gain", "1.5"]),
    dict(rf_mode="client", rf_token="0123456789abcdef0123", backend_args=["--rf-remote", "10.0.0.2"]),
    dict(rf_mode="server", rf_token="0123456789abcdef0123", backend_args=["--rf-listen", "0.0.0.0", "--dqpsk-rtcm"]),
    dict(rf_mode="client", rf_token="short"),
    dict(rf_mode="bogus"),
    dict(services_only=True, rf_mode="client", rf_token="0123456789abcdef0123"),
]


@pytest.mark.parametrize("options", OPTIONS, ids=lambda o: json.dumps(o, ensure_ascii=True)[:60])
def test_the_plan_matches_the_python_supervisor(tmp_path, monkeypatch, options):
    marker = str(tmp_path / "stop")
    try:
        expected = python_plan(monkeypatch, options, marker)
    except ValueError as error:
        expected = dict(error=str(error))
    mine = native_plan(options, marker)
    if "error" in expected:
        assert "error" in mine, mine
        return
    for plan in (expected, mine):
        plan.pop("service_python", None)
        plan.pop("backend_python", None)
    for process in mine["processes"]:
        process["python_executable"] = process["python_executable"].replace("/", "\\")
    assert normalized(mine) == normalized(expected)


def test_socket_overrides_from_the_environment(tmp_path, monkeypatch):
    environment = {"STD_T98_MULTI_STATUS_SOCKET": "127.0.0.1:50111", "STD_T98_MULTI_CONTROL_SOCKET": "127.0.0.1:50112"}
    for key, value in environment.items():
        monkeypatch.setenv(key, value)
    import importlib
    from ipc.transport import _tcp
    monkeypatch.setattr(_tcp, "DEFAULT_MULTI_STATUS_SOCKET_PATH", environment["STD_T98_MULTI_STATUS_SOCKET"])
    monkeypatch.setattr(_tcp, "DEFAULT_MULTI_CONTROL_SOCKET_PATH", environment["STD_T98_MULTI_CONTROL_SOCKET"])
    from ipc.transport import uds_seqpacket
    monkeypatch.setattr(uds_seqpacket, "DEFAULT_MULTI_STATUS_SOCKET_PATH", environment["STD_T98_MULTI_STATUS_SOCKET"], raising=False)
    monkeypatch.setattr(uds_seqpacket, "DEFAULT_MULTI_CONTROL_SOCKET_PATH", environment["STD_T98_MULTI_CONTROL_SOCKET"], raising=False)
    mine = native_plan({}, str(tmp_path / "stop"), environment)
    assert mine["status_socket"] == "127.0.0.1:50111" and mine["control_socket"] == "127.0.0.1:50112"
    assert ["--status-socket", "127.0.0.1:50111"] == mine["processes"][0]["args"][1:3]


def test_the_native_protocol_program_follows_its_manifest(tmp_path):
    mine = native_plan({}, str(tmp_path / "stop"))
    protocol = mine["processes"][0]
    manifest = json.loads((APP / "core" / "native" / "protocol_service.json").read_text(encoding="utf-8"))
    assert protocol["native"] is True and protocol["script"].endswith(manifest["library"])
    assert native_plan({}, str(tmp_path / "stop"), {"STD_T98_PROTOCOL_NATIVE": "0"})["processes"][0]["native"] is False
    assert sup.native_protocol_program(APP) is not None


def test_json_dumps_of_arguments_matches_python():
    from core.pipeline.stack_supervisor import json as _json  # noqa: F401  (json.dumps is what the supervisor uses)
    arguments = ["plain", "with space", 'quo"te', "back\\slash", "日本語", "😀", "\x00\x1f\x7f", "tab\tnl\nff\fbs\b", "é", ""]
    request = dict(options=dict(repo_root=str(APP), service_python=PYTHON, backend_python=PYTHON, backend_args=arguments), marker="M")
    out = subprocess.run([str(EXE)], input=json.dumps(request).encode(), capture_output=True, timeout=120)
    audio = next(p for p in json.loads(out.stdout.decode("utf-8"))["processes"] if p["name"] == "audio")
    assert audio["args"][audio["args"].index("--rf-args-json") + 1] == json.dumps(tuple(arguments))
