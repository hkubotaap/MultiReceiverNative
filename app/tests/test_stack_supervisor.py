# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import os
from pathlib import Path

import pytest

import core.pipeline.stack_supervisor as supervisor_mod
from core.pipeline.stack_supervisor import StackSupervisor, StatusAggregator
from core.pipeline.multi_stack_dashboard import ProcessView
from ipc.message_schema import (
    ControlSquelchPacket,
    ControlGainPacket,
    ControlCorrectIQPacket,
    STATUS_SOURCE_AUDIO,
    STATUS_SOURCE_PROTOCOL,
    STATUS_SOURCE_RF,
    StatusPacket,
)


_real_secret_models_present = supervisor_mod.secret_models_present


def _fake_resolve(monkeypatch, service_python="/fake/env/python", backend_python="/fake/sys/python"):
    def resolver(override, candidate_paths, import_checks, role_name):
        if role_name == "RF backend":
            return Path(backend_python)
        return Path(service_python)

    monkeypatch.setattr(supervisor_mod, "_resolve_python", resolver)
    monkeypatch.setattr(supervisor_mod, "resolve_status_socket_path", lambda channel_count: "/tmp/status.sock")
    monkeypatch.setattr(supervisor_mod, "resolve_control_socket_path", lambda: "/tmp/control.sock")
    monkeypatch.setattr(supervisor_mod, "secret_models_present", lambda repo_root: True)


@pytest.mark.skipif(os.name == "nt", reason="asserts POSIX path-string form (str(Path) uses backslashes on Windows)")
def test_resolve_builds_specs_and_process_views(monkeypatch):
    _fake_resolve(monkeypatch)
    sup = StackSupervisor(repo_root=Path("/tmp/std-t98-tools"))
    specs = sup.resolve()

    assert [s.name for s in specs] == ["protocol", "secret", "audio", "backend"]
    assert [v.name for v in sup.process_views] == ["protocol", "secret", "audio", "backend"]
    assert specs[0].args == ("--headless", "--status-socket", "/tmp/status.sock")
    assert specs[3].args == ("--control-socket", "/tmp/control.sock")
    assert str(specs[3].python_executable) == "/fake/sys/python"
    assert sup.mode_label == "full-stack"
    assert sup.control_socket_path == "/tmp/control.sock"


def test_resolve_services_only_skips_backend(monkeypatch):
    _fake_resolve(monkeypatch)
    sup = StackSupervisor(repo_root=Path("/tmp/std-t98-tools"), services_only=True)
    specs = sup.resolve()

    assert [s.name for s in specs] == ["protocol", "secret", "audio"]
    assert sup.backend_python is None
    assert sup.mode_label == "services-only"
    # No managed backend, so there is nothing to send live control to.
    assert sup.control_socket_path is None


def test_rf_server_only_launches_rf_and_keeps_token_out_of_command(monkeypatch):
    _fake_resolve(monkeypatch)
    token = "test-server-access-key-0123456789"
    sup = StackSupervisor(repo_root=Path("/tmp/std-t98-tools"), rf_mode="server", rf_token=token,
                          backend_args=("--rf-listen", "127.0.0.1", "--rf-port", "9850"))
    specs = sup.resolve()
    assert len(specs) == 1 and specs[0].name == "backend"
    assert specs[0].script_path.name == "std_t98_rf_server.py"
    assert dict(specs[0].environment)["STD_T98_RF_TOKEN"] == token
    assert token not in " ".join(sup.dry_run_lines())
    assert not sup.include_secret and sup.mode_label == "rf-server"


def test_missing_secret_models_skip_secret_service(monkeypatch, tmp_path):
    # The distribution ships without models/secret_voice; the stack must run
    # without the secret service instead of spawning one that exits.
    _fake_resolve(monkeypatch)
    monkeypatch.setattr(supervisor_mod, "secret_models_present", _real_secret_models_present)
    sup = StackSupervisor(repo_root=tmp_path, services_only=True)
    names = [spec.name for spec in sup.resolve()]
    assert "secret" not in names and not sup.include_secret
    models = tmp_path / "models" / "secret_voice"
    models.mkdir(parents=True)
    for name in supervisor_mod.SECRET_MODEL_FILES:
        (models / name).write_bytes(b"")
    sup = StackSupervisor(repo_root=tmp_path, services_only=True)
    assert "secret" in [spec.name for spec in sup.resolve()]


def test_network_metrics_reach_frontend():
    aggregator = StatusAggregator()
    state = {"mode": "server", "endpoint": "127.0.0.1:9850", "bytes": 4000, "clients": 2}
    packet = StatusPacket.from_dict(sequence=0, monotonic_ns=0, source=STATUS_SOURCE_RF,
                                   channel_id=0, payload_dict={"rf_network": state})
    assert aggregator.apply_packet(packet)
    assert aggregator.rf_network == state


def test_stop_allows_recording_key_restoration_to_finish_before_termination(monkeypatch, tmp_path):
    from types import SimpleNamespace
    sup = StackSupervisor(repo_root=tmp_path)
    marker_dir = tmp_path / "audio-stop"
    marker_dir.mkdir()
    events = []

    def wait(timeout):
        assert (marker_dir / "stop").exists()
        events.append(("wait", timeout))

    process = SimpleNamespace(poll=lambda: None, wait=wait)
    sup._audio_stop_directory = SimpleNamespace(name=str(marker_dir), cleanup=lambda: None)
    sup._processes = [("audio", process)]
    monkeypatch.setattr(supervisor_mod, "_terminate_processes", lambda processes: events.append(("terminate", len(processes))))
    sup.stop()
    assert events == [("wait", supervisor_mod.AUDIO_STOP_TIMEOUT), ("terminate", 1)]
    assert supervisor_mod.AUDIO_STOP_TIMEOUT >= 36


def test_rf_modes_have_private_ipc_and_only_backend_gets_access_key(monkeypatch):
    _fake_resolve(monkeypatch)
    servers = [StackSupervisor(repo_root=Path("/tmp/std-t98-tools"), rf_mode=mode,
                rf_token="test-access-key-0123456789", no_secret=True) for mode in ("server", "client")]
    try:
        for supervisor in servers:
            supervisor.resolve()
            for spec in supervisor.process_specs:
                environment = dict(spec.environment)
                assert environment["STD_T98_MULTI_STATUS_SOCKET"] == supervisor.status_socket_path
                assert ("STD_T98_RF_TOKEN" in environment) == (spec.name == "backend")
        assert servers[0].status_socket_path != servers[1].status_socket_path
        assert servers[0].control_socket_path != servers[1].control_socket_path
    finally:
        for supervisor in servers:
            supervisor.stop()


def test_dry_run_lines_include_backend_args(monkeypatch):
    _fake_resolve(monkeypatch)
    sup = StackSupervisor(
        repo_root=Path("/tmp/std-t98-tools"),
        backend_args=["--replay", "capture.cf32"],
    )
    lines = sup.dry_run_lines()

    assert any(line.startswith("backend:") and "--replay capture.cf32" in line for line in lines)
    assert len(lines) == 4


def test_status_aggregator_folds_channel_and_service_state():
    aggregator = StatusAggregator()
    aggregator.set_process_views([
        ProcessView(name="protocol", python_executable="/x", script_name="protocol.py"),
    ])

    channel_packet = StatusPacket.from_dict(
        sequence=0,
        monotonic_ns=0,
        source=STATUS_SOURCE_PROTOCOL,
        channel_id=5,
        payload_dict={"event": "channel_state", "rx_status": "OPEN", "protocol_status": "Traffic->IPC"},
    )
    assert aggregator.apply_packet(channel_packet) is True
    assert aggregator.channels[5].rx_status == "OPEN"

    service_packet = StatusPacket.from_dict(
        sequence=1,
        monotonic_ns=0,
        source=STATUS_SOURCE_PROTOCOL,
        channel_id=0,
        payload_dict={"event": "service_metrics", "summary": "frames=10 active=1"},
    )
    assert aggregator.apply_packet(service_packet) is True
    assert aggregator.process_views[0].detail == "frames=10 active=1"

    # Audio status on the same channel updates without touching protocol fields.
    audio_packet = StatusPacket.from_dict(
        sequence=2,
        monotonic_ns=0,
        source=STATUS_SOURCE_AUDIO,
        channel_id=5,
        payload_dict={"event": "channel_state", "audio_status": "Playing"},
    )
    assert aggregator.apply_packet(audio_packet) is True
    assert aggregator.channels[5].audio_status == "Playing"
    assert aggregator.channels[5].rx_status == "OPEN"


class _FakeProcess:
    def __init__(self, pid=123):
        self.pid = pid

    def poll(self):
        return None  # still alive


class _FakeStatusReceiver:
    def __init__(self, payloads):
        self._payloads = list(payloads)

    def recv(self, timeout_ms=None):
        return self._payloads.pop(0) if self._payloads else None


def test_start_marks_all_processes_starting_not_running(monkeypatch):
    _fake_resolve(monkeypatch)
    monkeypatch.setattr(supervisor_mod, "_spawn_process", lambda spec, **kw: (_FakeProcess(), None))
    monkeypatch.setattr(supervisor_mod, "UdsSeqpacketReceiver", lambda path: _FakeStatusReceiver([]))
    monkeypatch.setattr(supervisor_mod, "UdsSeqpacketServer", lambda path: object())

    sup = StackSupervisor(repo_root=Path("/tmp/std-t98-tools"))
    sup.start()

    # Alive is not the same as ready: a process (esp. the backend, still
    # opening a possibly slow SDR) starts silent, not RUNNING.
    assert [v.state for v in sup.process_views] == ["STARTING"] * 4


def test_poll_promotes_only_the_process_that_actually_reported_in(monkeypatch):
    _fake_resolve(monkeypatch)
    sup = StackSupervisor(repo_root=Path("/tmp/std-t98-tools"))
    sup.resolve()
    sup._started = True
    sup._processes = [(view.name, _FakeProcess()) for view in sup.process_views]
    for view in sup.process_views:
        view.state = "STARTING"

    packet = StatusPacket.from_dict(
        sequence=0,
        monotonic_ns=0,
        source=STATUS_SOURCE_RF,
        channel_id=0,
        payload_dict={"event": "service_metrics", "summary": "sync=0 ipc=0/0"},
    )
    sup._status_receiver = _FakeStatusReceiver([packet.encode()])

    changed = sup.poll(timeout_ms=0)

    assert changed is True
    by_name = {v.name: v.state for v in sup.process_views}
    assert by_name["backend"] == "RUNNING"
    # No packet arrived from these -- a live-but-silent backend must not drag
    # the others (or itself, before its first report) along with it.
    assert by_name["protocol"] == "STARTING"
    assert by_name["secret"] == "STARTING"
    assert by_name["audio"] == "STARTING"


def test_set_squelch_without_control_server_returns_false():
    sup = StackSupervisor(repo_root=Path("/tmp/std-t98-tools"))
    assert sup.set_squelch(-40.0) is False


def test_set_squelch_sends_encoded_packet_to_control_server():
    sent = []

    class FakeControlServer:
        def send(self, payload):
            sent.append(payload)
            return True

    sup = StackSupervisor(repo_root=Path("/tmp/std-t98-tools"))
    sup._control_server = FakeControlServer()

    assert sup.set_squelch(-42.5) is True
    assert sent == [ControlSquelchPacket(threshold_db=-42.5).encode()]


def test_gain_and_correct_iq_commands_use_control_socket():
    sent = []

    class FakeControlServer:
        def send(self, payload):
            sent.append(payload)
            return True

    sup = StackSupervisor(repo_root=Path("/tmp/std-t98-tools"))
    assert not sup.set_gain(True, 80)
    assert not sup.set_correct_iq(True)
    sup._control_server = FakeControlServer()
    assert sup.set_gain(False, 65)
    assert sup.set_correct_iq(True)
    assert sup.set_correct_iq(False)
    assert sent == [ControlGainPacket(False, 65).encode(),
                    ControlCorrectIQPacket(True).encode(), ControlCorrectIQPacket(False).encode()]


# ---- the RF backend as rf_backend.exe: DeferredBackend ------------------------------------------------------

class _FakeProcess:
    def __init__(self, code=None):
        self.code, self.pid, self.terminated = code, 4242, False

    def poll(self):
        return self.code

    def terminate(self):
        self.terminated = True
        self.code = -15 if self.code is None else self.code

    def kill(self):
        self.terminate()

    def wait(self, timeout=None):
        return self.code


def _deferred(monkeypatch, tmp_path, planner_code):
    from pathlib import Path
    from core.pipeline import stack_supervisor as sup
    spawned, started = [], []
    planner = _FakeProcess(None)

    def fake_spawn(spec, passthrough_output=False, announce_start=False):
        spawned.append(spec)
        return (planner if spec.name == "backend-plan" else _FakeProcess(None)), f"log-{spec.name}"
    monkeypatch.setattr(sup, "_spawn_process", fake_spawn)
    spec = sup.ProcessSpec("backend", Path("pythonw.exe"), Path("std_t98_30ch_multi_rf_backend.py"),
                           args=("--config", "x.toml", "--control-socket", "127.0.0.1:48816"),
                           environment=(("A", "1"),))
    backend = sup.DeferredBackend(spec, Path("rf_backend.exe"), "127.0.0.1:48813", on_started=started.append)
    return sup, backend, planner, spawned, started


def test_the_program_starts_when_the_plan_is_written(monkeypatch, tmp_path):
    sup, backend, planner, spawned, started = _deferred(monkeypatch, tmp_path, 0)
    assert [s.name for s in spawned] == ["backend-plan"] and spawned[0].args[-2:] == ("--write-plan", str(backend.plan_path))
    assert backend.poll() is None and not started          # the planner is still working
    planner.code = 0
    assert backend.poll() is None and len(started) == 1     # rf_backend.exe is running now
    program = spawned[1]
    assert program.native and program.name == "backend" and program.python_executable.name == "rf_backend.exe"
    assert program.args == ("--plan", str(backend.plan_path), "--delete-plan", "--radio", "--status-socket",
                            "127.0.0.1:48813", "--control-socket", "127.0.0.1:48816")
    assert dict(program.environment)["A"] == "1" and "Library" in dict(program.environment)["PATH"]
    assert backend.log_file == "log-backend"


def test_the_python_backend_runs_when_the_program_does_not_cover_the_receiver(monkeypatch, tmp_path):
    sup, backend, planner, spawned, started = _deferred(monkeypatch, tmp_path, 3)
    planner.code = sup.PLAN_NOT_USED
    assert backend.poll() is None
    assert spawned[1].name == "backend" and not spawned[1].native and "--write-plan" not in spawned[1].args


def test_a_failed_plan_is_the_backends_exit(monkeypatch, tmp_path):
    sup, backend, planner, spawned, started = _deferred(monkeypatch, tmp_path, 1)
    planner.code = 1
    assert backend.poll() == 1 and backend.poll() == 1 and len(spawned) == 1
    assert backend.log_file == "log-backend-plan"           # its traceback explains the exit


def test_stopping_before_the_plan_is_ready_starts_nothing(monkeypatch, tmp_path):
    sup, backend, planner, spawned, started = _deferred(monkeypatch, tmp_path, 0)
    backend.terminate()
    planner.code = 0
    assert backend.poll() == 0 and len(spawned) == 1 and planner.terminated
