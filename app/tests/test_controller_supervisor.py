# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's C++ Supervisor (controller_stack.exe) driven with fake services: status flow, process states, exit messages,
stall detection, the stop sequence, control messages, the backend's planner flow."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import textwrap
import time

import pytest

from ipc import message_schema as m

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_stack.exe", NATIVE / "build" / "controller_stack.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None or os.name != "nt", reason="controller_stack.exe is not built")
PYTHON = r"D:\ai\DCR_Receiver\python\python.exe"

# A fake service: connects to the status socket and publishes what the script says, optionally follows the stop file, exits.
SERVICE = r'''
import json, os, socket, struct, sys, time
sys.path.insert(0, %(app)r)
from ipc.message_schema import StatusPacket
args = sys.argv[1:]
def value(flag, default=None):
    return args[len(args) - 1 - args[::-1].index(flag) + 1] if flag in args else default
host, _, port = value("--status-socket").rpartition(":")
source, channel = int(value("--source", "1")), int(value("--channel", "0"))
payloads = json.loads(value("--payloads", "[]"))
sock = socket.create_connection((host, int(port)))
def send(payload):
    data = StatusPacket.from_dict(0, 1, source, channel, payload).encode()
    sock.sendall(len(data).to_bytes(4, "big") + data)
for payload in payloads:
    send(payload)
    time.sleep(float(value("--gap", "0.05")))
for line in json.loads(value("--print", "[]")):
    print(line, flush=True)
mode = value("--mode", "wait")
stop_file = value("--stop-file")
deadline = time.time() + float(value("--life", "60"))
beat = float(value("--beat", "0"))
while time.time() < deadline:
    if mode == "exit-code":
        sys.exit(int(value("--code")))
    if mode == "follow-stop" and stop_file and os.path.exists(stop_file):
        time.sleep(float(value("--exit-delay", "0")))
        sys.exit(0)
    if beat:
        send(json.loads(value("--beat-payload", "{}")))
        time.sleep(beat)
    else:
        time.sleep(0.05)
'''

# A fake backend that is also the control client: writes every control packet it receives to a file.
CONTROL_CLIENT = r'''
import socket, sys, time
sys.path.insert(0, %(app)r)
args = sys.argv[1:]
def value(flag):
    return args[args.index(flag) + 1]
host, _, port = value("--control-socket").rpartition(":")
sock = socket.create_connection((host, int(port)))
out = open(value("--out"), "a")
buffer = b""
deadline = time.time() + 30
sock.settimeout(0.2)
while time.time() < deadline:
    try:
        chunk = sock.recv(65536)
    except socket.timeout:
        continue
    if not chunk:
        break
    buffer += chunk
    while len(buffer) >= 4 and len(buffer) >= 4 + int.from_bytes(buffer[:4], "big"):
        size = int.from_bytes(buffer[:4], "big")
        out.write(buffer[4:4 + size].hex() + "\n"); out.flush()
        buffer = buffer[4 + size:]
'''


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def scripts(tmp_path):
    service, client = tmp_path / "service.py", tmp_path / "control_client.py"
    service.write_text(SERVICE % dict(app=str(APP)), encoding="utf-8")
    client.write_text(CONTROL_CLIENT % dict(app=str(APP)), encoding="utf-8")
    return service, client


def fake(name, script, *args):
    return dict(name=name, program=PYTHON, script=str(script), args=[str(script), *map(str, args)])


def run_stack(processes, duration=4, actions=(), hooks=None, options=None, status=None, control=None):
    status, control = status or f"127.0.0.1:{free_port()}", control or f"127.0.0.1:{free_port()}"
    request = dict(options=dict(repo_root=str(APP), service_python=PYTHON, backend_python=PYTHON, **(options or {})),
                   hooks=dict(processes=[dict(p, args=[a.replace("STATUS", status).replace("CONTROL", control) for a in p["args"]]) for p in processes],
                              status_socket=status, control_socket=control, **(hooks or {})),
                   duration=duration, actions=list(actions))
    result = subprocess.run([str(EXE)], input=json.dumps(request).encode("utf-8"), capture_output=True, timeout=duration + 60)
    lines = [json.loads(line) for line in result.stdout.decode("utf-8").splitlines() if line.strip()]
    return lines


def reports(lines):
    return [line for line in lines if "states" in line]


def test_status_flows_and_processes_become_running(scripts):
    service, _ = scripts
    payload = json.dumps([dict(event="channel_state", rx_status="OPEN", protocol_status="Voice", csm="A1")])
    lines = run_stack([fake("protocol", service, "--status-socket", "STATUS", "--source", 1, "--channel", 3, "--payloads", payload),
                       fake("audio", service, "--status-socket", "STATUS", "--source", 2, "--channel", 3, "--payloads",
                            json.dumps([dict(event="channel_state", audio_status="Playing")])),
                       fake("backend", service, "--status-socket", "STATUS", "--source", 5, "--payloads",
                            json.dumps([dict(spectrum=dict(seq=1, bins="AAAA", center_hz=351.3e6, rate=8e5))]))], duration=3,
                      hooks=dict(audio_stop_timeout_ms=1500))
    last = reports(lines)[-1]
    assert {name: info["state"] for name, info in last["states"].items()} == {"protocol": "RUNNING", "audio": "RUNNING", "backend": "RUNNING"}
    assert last["channels"] == 1 and last["has_spectrum"] and last["first_channel"]["csm"] == "A1"
    assert lines[-1]["stopped_in"] < 6 and lines[-1]["exit_message"] == ""


def test_a_child_that_exits_is_reported_with_its_log_tail(scripts):
    service, _ = scripts
    lines = run_stack([fake("protocol", service, "--status-socket", "STATUS", "--print", json.dumps(["starting", "", "boom: it broke"]),
                            "--mode", "exit-code", "--code", 5, "--payloads", "[]")], duration=10)
    final = lines[-1]
    assert final["exit_code"] == 5
    assert final["exit_message"] == "protocol service exited with status 5\nstarting\nboom: it broke"
    assert reports(lines)[-1]["states"]["protocol"]["state"] == "EXITED"


def test_a_silent_backend_is_stalled_and_recovers(scripts):
    service, _ = scripts
    # reports once, is silent 2.5 s, then reports every 0.2 s
    script = scripts[0].parent / "backend.py"
    script.write_text(SERVICE % dict(app=str(APP)) + "\n", encoding="utf-8")
    lines = run_stack([fake("backend", service, "--status-socket", "STATUS", "--source", 5, "--payloads", json.dumps([dict(rf_note=1)]),
                            "--gap", 2.5, "--beat", 0.2, "--beat-payload", json.dumps(dict(rf_note=2)), "--life", 12)],
                      duration=7, hooks=dict(stall_seconds=1.5))
    states = [r["states"]["backend"]["state"] for r in reports(lines)]
    assert "RUNNING" in states and "STALLED" in states
    assert states.index("STALLED") > states.index("RUNNING") and states[-1] == "RUNNING"


def test_stop_waits_for_the_audio_service_to_close_itself(scripts):
    service, _ = scripts
    lines = run_stack([fake("audio", service, "--status-socket", "STATUS", "--source", 2, "--channel", 1, "--payloads",
                            json.dumps([dict(event="channel_state", audio_status="Idle")]), "--mode", "follow-stop", "--exit-delay", 1.5)],
                      duration=1.5)
    # the supervisor appends --stop-file <marker> itself; the fake reads the last one given
    final = lines[-1]
    assert 1.0 < final["stopped_in"] < 6 and final["exit_code"] == 0


def test_stop_ends_an_audio_service_that_ignores_the_stop_file(scripts):
    service, _ = scripts
    started = time.time()
    lines = run_stack([fake("audio", service, "--status-socket", "STATUS", "--source", 2, "--channel", 1, "--payloads",
                            json.dumps([dict(event="channel_state", audio_status="Idle")]), "--mode", "wait", "--life", 120)],
                      duration=1, hooks=dict(audio_stop_timeout_ms=1500))
    assert 1.4 < lines[-1]["stopped_in"] < 8 and time.time() - started < 40


def test_control_messages_reach_the_backend_with_the_python_bytes(scripts, tmp_path):
    service, client = scripts
    out = tmp_path / "controls.txt"
    lines = run_stack([fake("backend", client, "--control-socket", "CONTROL", "--out", out)], duration=5, actions=[
        dict(at=1.0, do="squelch", value=-95), dict(at=1.3, do="gain", auto=True, value=12.5, hardware_agc=False),
        dict(at=1.6, do="band", center_hz=146934375.0, channels=9, backend_args=["--band", "t99_146"]),
        dict(at=1.9, do="iq_capture", path=str(tmp_path / "a.cf32"), seconds=5)])
    assert [line["ok"] for line in lines if "action" in line] == [True, True, True, True]
    received = [bytes.fromhex(line) for line in out.read_text().split()]
    assert received == [m.ControlSquelchPacket(-95).encode(), m.ControlGainPacket(True, 12.5, False).encode(),
                        m.ControlBandPacket(146934375.0, 9).encode(), m.ControlIqCapturePacket(5, str(tmp_path / "a.cf32")).encode()]


def test_controls_fail_until_the_backend_connects(scripts):
    service, client = scripts
    lines = run_stack([fake("backend", service, "--status-socket", "STATUS", "--source", 5, "--payloads", "[]")], duration=2,
                      actions=[dict(at=0.5, do="squelch", value=-80)])
    assert [line["ok"] for line in lines if "action" in line] == [False]     # nothing connected to the control socket


def test_a_band_switch_drops_the_old_band_state(scripts, tmp_path):
    service, client = scripts
    channel = json.dumps([dict(event="channel_state", rx_status="OPEN", csm="Z9")])
    lines = run_stack([fake("protocol", service, "--status-socket", "STATUS", "--source", 1, "--channel", 4, "--payloads", channel),
                       fake("backend", client, "--control-socket", "CONTROL", "--out", tmp_path / "c.txt")], duration=4,
                      actions=[dict(at=2.0, do="band", center_hz=351293750.0, channels=97, backend_args=["--band", "351"])])
    counts = [r["channels"] for r in reports(lines)]
    assert counts[0] in (0, 1) and max(counts) == 1 and counts[-1] == 0


def planner_scripts(tmp_path, planner_code, marker):
    planner = tmp_path / "std_t98_30ch_multi_rf_backend.py"
    planner.write_text(textwrap.dedent(f"""
        import sys, time
        args = sys.argv[1:]
        print("planner args: " + " ".join(args), flush=True)
        if "--write-plan" in args:
            open(args[args.index("--write-plan") + 1], "w").write("{{}}")
            sys.exit({planner_code})
        open({str(marker)!r}, "w").write("python backend ran")   # the Python backend itself (plan not used)
        time.sleep(30)
    """), encoding="utf-8")
    program = tmp_path / "fake_backend.py"
    program.write_text(textwrap.dedent(f"""
        import json, os, sys, time
        open({str(marker)!r}, "w").write(json.dumps(dict(argv=sys.argv[1:], path_head=os.environ.get("PATH", "")[:200])))
        time.sleep(30)
    """), encoding="utf-8")
    return planner, program


@pytest.mark.parametrize("planner_code", [0, 3, 2])
def test_the_backend_starts_through_its_planner(tmp_path, planner_code, monkeypatch):
    monkeypatch.setenv("STD_T98_RF_PLANNER", "python")   # this test's planner is a script, not rfplan_plan.exe
    marker = tmp_path / "marker.txt"
    planner, program = planner_scripts(tmp_path, planner_code, marker)
    spec = dict(name="backend", program=PYTHON, script=str(planner), args=[str(planner), "--status-socket", "STATUS", "--rf-stop-file", "X",
                                                                      "--control-socket", "CONTROL"])
    lines = run_stack([spec], duration=6, hooks=dict(rf_program=PYTHON, rf_program_prefix=[str(program)]), options=dict(backend_args=[]))
    final = lines[-1]
    if planner_code == 0:        # the program starts with the plan, the stop file and the sockets; PATH gains python\Library\bin
        info = json.loads(marker.read_text())
        argv = info["argv"]
        assert argv[0] == "--plan" and argv[2:5] == ["--delete-plan", "--radio", "--status-socket"] and "--control-socket" in argv
        assert "--stop-file" in argv and info["path_head"].lower().startswith(str(Path(PYTHON).parent / "Library" / "bin").lower())
        assert final["exit_message"] == ""
        backend = reports(lines)[-1]["states"]["backend"]
        assert backend["python_executable"] == PYTHON
        assert backend["script_name"] == Path(PYTHON).name
    elif planner_code == 3:      # the plan is not used: the Python backend runs instead of the program
        assert marker.read_text() == "python backend ran"
        assert final["exit_message"] == ""
        backend = reports(lines)[-1]["states"]["backend"]
        assert backend["python_executable"] == PYTHON
        assert backend["script_name"] == planner.name
    else:                        # the planner failed: the message carries its output
        assert final["exit_code"] == 2 and final["exit_message"].startswith("backend service exited with status 2\nplanner args:")


def test_native_replay_starts_the_file_input_instead_of_a_radio(tmp_path, monkeypatch):
    monkeypatch.setenv("STD_T98_RF_PLANNER", "python")  # this fixture's planner is a script
    marker = tmp_path / "replay.json"
    planner, program = planner_scripts(tmp_path, 0, marker)
    capture = tmp_path / "capture with spaces.cf32"
    spec = dict(name="backend", program=PYTHON, script=str(planner),
                args=[str(planner), "--replay", str(capture), "--status-socket", "STATUS", "--control-socket", "CONTROL"])
    lines = run_stack([spec], duration=3, hooks=dict(rf_program=PYTHON, rf_program_prefix=[str(program)]))
    args = json.loads(marker.read_text())["argv"]
    assert "--radio" not in args and "--realtime-replay" in args
    assert args[args.index("--replay") + 1] == str(capture)
    assert lines[-1]["exit_message"] == ""
