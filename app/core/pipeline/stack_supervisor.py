#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
#
# Based in part on std-t98-tools (https://github.com/tallcat4/std-t98-tools, GPL-3.0, Copyright (C) the std-t98-tools authors).
# Modified in 2026 for MultiReceiverNative (ported to the native C/C++ version, with changes).
# Upstream version: 2026-09-14 (commit 4d2ab5e). Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
"""Reusable supervisor for the split STD-T98 multi-channel stack.

This holds everything the terminal launcher and the desktop GUI share: locating
the two Python interpreters, building the process specs, spawning and tearing
down the children, and folding the status socket into the ChannelView /
ProcessView state both front-ends render. The front-ends differ only in how they
draw that state and drive the poll loop.
"""

import os
import hashlib
import json
import signal
import socket
import shutil
import subprocess
import tempfile
import threading
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path

from core.audio.health_log import PID_FILE   # name -> pid, read by the audio health log
from core.audio.reception_quality import validated_snapshot
from core.pipeline import child_job, stream_recorder
from core.pipeline.multi_stack_dashboard import ChannelView, ProcessView
from ipc.message_schema import (
    STATUS_SOURCE_AUDIO,
    STATUS_SOURCE_PROTOCOL,
    STATUS_SOURCE_RF,
    STATUS_SOURCE_SECRET,
    ControlSquelchPacket,
    ControlGainPacket,
    ControlHackRFGainPacket,
    ControlCorrectIQPacket,
    ControlFreqAutoPacket,
    ControlBandPacket,
    StatusPacket,
)
from ipc.transport.uds_seqpacket import (
    UdsSeqpacketReceiver,
    UdsSeqpacketServer,
    resolve_control_socket_path,
    resolve_status_socket_path,
)


# STD_T98_NO_GR=1 runs the backend on the native runtime (core/rf/native_flow.py), which needs no GNU Radio.
BACKEND_IMPORT_CHECKS = (("import numpy",) if os.environ.get("STD_T98_NO_GR", "") in ("1", "true", "yes")
                         else ("from gnuradio import gr",))   # the SDR layer (core/rf/sdrio) is checked when the backend opens the radio
# Recording I/O drains for up to 5 s, then key restoration for up to 30 s.
AUDIO_STOP_TIMEOUT = 40
# Required for protocol/audio. onnxruntime is NOT here: it is only needed by
# the optional secret (privacy-key) service, checked separately so a lighter
# install without it still runs and plays clear voice.
# The AMBE+2 voice decoder is bundled at app/vendor/ambe2 (loaded by
# core.audio.independent_ambe); no separate import check is needed.
SERVICE_IMPORT_CHECKS = (
    "import sounddevice",
)
# The secret service runs the classifiers under onnxruntime (bundled .onnx
# models); torch is only needed to re-export the models, not at runtime.
SECRET_IMPORT_CHECKS = (
    "import onnxruntime",
)
IMPORT_CHECK_CODE = (
    "import sys\n"
    "for statement in sys.argv[1:]:\n"
    "    try:\n"
    "        exec(statement, {})\n"
    "    except Exception:\n"
    "        sys.exit(1)\n"
    "sys.exit(0)\n"
)
IMPORT_CHECK_TIMEOUT_SEC = 5.0
SOURCE_PROCESS_NAMES = {
    STATUS_SOURCE_PROTOCOL: "protocol",
    STATUS_SOURCE_AUDIO: "audio",
    STATUS_SOURCE_SECRET: "secret",
    STATUS_SOURCE_RF: "backend",
}
# Processes that report continuously while working; silence = stalled.
# (The protocol/audio/secret services only report when there is traffic.)
STALL_WATCHED_PROCESSES = ("backend",)
STALL_SECONDS = 5.0


@dataclass(frozen=True)
class ProcessSpec:
    name: str
    python_executable: Path
    script_path: Path
    args: tuple[str, ...] = ()
    environment: tuple[tuple[str, str], ...] = ()
    native: bool = False      # python_executable is the program itself (script_path names it too)


NATIVE_PROTOCOL_ENV = "STD_T98_PROTOCOL_NATIVE"


def native_protocol_program(repo_root):
    """protocol_service.exe (native_ui/src/protocol_service_main.c) when the build in core/native matches its
    manifest, else None (the Python protocol service). STD_T98_PROTOCOL_NATIVE=0 keeps the Python service."""
    if os.environ.get(NATIVE_PROTOCOL_ENV) == "0" or os.name != "nt":
        return None
    folder = Path(repo_root) / "core" / "native"
    try:
        manifest = json.loads((folder / "protocol_service.json").read_text(encoding="utf-8"))
        program = folder / manifest["library"]
        if (manifest.get("abi") != 1 or program.name != manifest["library"] or program.suffix.lower() != ".exe"
                or hashlib.sha256(program.read_bytes()).hexdigest() != manifest["sha256"]):
            return None
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return program


NATIVE_SECRET_ENV = "STD_T98_SECRET_NATIVE"


def native_secret_program(repo_root):
    """native_ui/bin/secret_service_native.exe (native_ui/secret) when STD_T98_SECRET_NATIVE=1 and it is built, else None
    (the Python secret service). Opt-in until it has run alongside the Python one for a while."""
    if os.environ.get(NATIVE_SECRET_ENV) != "1" or os.name != "nt":
        return None
    program = Path(repo_root).parent / "native_ui" / "bin" / "secret_service_native.exe"
    return program if program.is_file() else None


NATIVE_AUDIO_ENV = "STD_T98_AUDIO_NATIVE"


def native_audio_program(repo_root):
    """native_ui/bin/audio_service_native.exe (native_ui/audio) when STD_T98_AUDIO_NATIVE=1 and it is built, else None
    (the Python audio service). Opt-in until it has been heard next to the Python one for a while."""
    if os.environ.get(NATIVE_AUDIO_ENV) != "1" or os.name != "nt":
        return None
    program = Path(repo_root).parent / "native_ui" / "bin" / "audio_service_native.exe"
    return program if program.is_file() else None


def _terminate_processes(processes):
    for process in processes:
        if process.poll() is None:
            # Windows' send_signal only accepts SIGTERM/CTRL_* and raises
            # ValueError for SIGINT, so terminate() there; POSIX gets a graceful
            # SIGINT so the child's handler can close sockets/audio cleanly.
            try:
                if os.name == "nt":
                    process.terminate()
                else:
                    process.send_signal(signal.SIGINT)
            except (ValueError, OSError):
                try:
                    process.terminate()
                except OSError:
                    pass

    for process in processes:
        if process.poll() is not None:
            continue
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass

    for process in processes:
        if process.poll() is not None:
            continue
        try:
            process.terminate()
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def _existing_candidates(candidate_paths):
    resolved = []
    seen = set()
    for candidate in candidate_paths:
        if not candidate:
            continue
        path = Path(candidate).expanduser()
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        if path.exists():
            resolved.append(path)
    return resolved


def _bundled_python_candidates(repo_root):
    """Interpreters shipped inside the distribution folder, for a portable
    "copy one folder and run" layout. Covers a bundled env next to the app
    (``<dist>/python``) whether the app lives at the dist root or under
    ``<dist>/app``, on both Windows (``python.exe``/``pythonw.exe``) and POSIX
    (``bin/python``).
    """
    root = Path(repo_root)
    bases = [root, root / "python", root.parent]
    candidates = []
    for base in bases:
        candidates.extend([
            base / "python" / "python.exe",
            base / "python" / "pythonw.exe",
            base / "python" / "bin" / "python",
        ])
    return candidates


# Successful interpreter checks, kept for the life of the GUI process: each check
# starts a python.exe (about 1 s per start for the services + backend), and the
# result does not change while the GUI runs. Failures are not kept, so a package
# installed afterwards is found on the next start.
_IMPORT_CHECK_OK = set()
_IMPORT_CHECK_LOCK = threading.Lock()


def _python_supports_import_checks(python_executable, import_checks):
    key = (str(python_executable), tuple(import_checks))
    with _IMPORT_CHECK_LOCK:   # a check already running (warm-up) is waited for, not repeated
        if key in _IMPORT_CHECK_OK:
            return True
        if _run_import_checks(python_executable, import_checks):
            _IMPORT_CHECK_OK.add(key)
            return True
        return False


def _run_import_checks(python_executable, import_checks):
    for import_check in import_checks:
        try:
            # Run once per candidate and module; without CREATE_NO_WINDOW each
            # python.exe probe flashes a console window on Windows.
            result = subprocess.run(
                [str(python_executable), "-c", IMPORT_CHECK_CODE, import_check],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=IMPORT_CHECK_TIMEOUT_SEC,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            return False

        if result.returncode != 0:
            return False

    return True


def warm_interpreter_checks(repo_root):
    """Run the start-time interpreter checks ahead (GUI start, background thread),
    so pressing 受信開始 does not wait for them. Errors are left to the real start."""
    supervisor = StackSupervisor(repo_root=Path(repo_root))
    for override, candidates, checks in (supervisor._service_python_search(),
                                         supervisor._backend_python_search()):
        try:
            _resolve_python(override, candidates, checks, "warm-up")
        except RuntimeError:
            pass


def _resolve_python(override, candidate_paths, import_checks, role_name):
    candidates = _existing_candidates(([override] if override else []) + list(candidate_paths))
    for candidate in candidates:
        if _python_supports_import_checks(candidate, import_checks):
            return candidate

    searched = ", ".join(str(candidate) for candidate in candidates) or "<none>"
    raise RuntimeError(
        f"Could not find a Python interpreter for {role_name} with required imports {import_checks}. "
        f"Searched: {searched}"
    )


SECRET_MODEL_FILES = ("ambe2_ffnn.onnx", "ambe2_hybrid.onnx")


def secret_models_present(repo_root):
    models = Path(repo_root) / "models" / "secret_voice"
    return all((models / name).is_file() for name in SECRET_MODEL_FILES)


def build_process_specs(repo_root, service_python, status_socket_path=None, backend_python=None, include_backend=True, backend_args=(), control_socket_path=None, include_secret=True, audio_args=()):
    service_python = Path(service_python)

    def _args():
        return ("--headless", "--status-socket", status_socket_path) if status_socket_path else ("--headless",)

    native_protocol = native_protocol_program(repo_root)
    process_specs = [
        ProcessSpec("protocol", native_protocol, native_protocol, args=_args(), native=True) if native_protocol else
        ProcessSpec(
            "protocol",
            service_python,
            repo_root / "std_t98_multi_protocol_service.py",
            args=_args(),
        ),
    ]
    native_secret = native_secret_program(repo_root) if include_secret else None
    if native_secret:
        process_specs.append(ProcessSpec("secret", native_secret, native_secret, args=_args(), native=True))
    elif include_secret:
        process_specs.append(ProcessSpec(
            "secret",
            service_python,
            repo_root / "std_t98_multi_secret_service.py",
            args=_args(),
        ))
    native_audio = native_audio_program(repo_root)
    process_specs.append(ProcessSpec("audio", native_audio, native_audio, args=(*_args(), *audio_args), native=True) if native_audio else ProcessSpec(
        "audio",
        service_python,
        repo_root / "std_t98_multi_audio_service.py",
        args=(*_args(), *audio_args),
    ))

    if include_backend:
        if backend_python is None:
            raise ValueError("backend_python is required when include_backend is True")
        control_args = ("--control-socket", control_socket_path) if control_socket_path else ()
        process_specs.append(ProcessSpec(
            "backend", Path(backend_python),
            repo_root / "std_t98_30ch_multi_rf_backend.py",
            args=(*backend_args, *control_args),
        ))

    return process_specs


# Real-time roles run above normal so a burst elsewhere (key search, GUI redraw, other
# apps) cannot delay the sample stream or the speaker. The RF backend runs at HIGH (its
# USB thread is already THREAD_PRIORITY_HIGHEST; the channel bank and sync threads were
# the ones other programs delayed); the speaker stays one step above normal. Not REALTIME:
# that class can starve the mouse, the disk and the audio driver.
PRIORITY_CLASS_NAMES = {"backend": "HIGH_PRIORITY_CLASS", "audio": "ABOVE_NORMAL_PRIORITY_CLASS"}
ABOVE_NORMAL_PRIORITY_ROLES = frozenset(PRIORITY_CLASS_NAMES)


def _write_pid_file(processes):
    try:
        PID_FILE.write_text(json.dumps({name: process.pid for name, process in processes}), encoding="utf-8")
    except OSError:
        pass


def _spawn_process(process_spec, passthrough_output=False, announce_start=False):
    child_env = os.environ.copy()
    child_env["PYTHONUNBUFFERED"] = "1"
    child_env.update(process_spec.environment)
    log_file = None
    if passthrough_output:
        stdout = None
        stderr = None
    else:
        # Not DEVNULL: keep the output so a non-zero exit can be explained.
        log_file = tempfile.NamedTemporaryFile(
            mode="w+", prefix=f"std-t98-{process_spec.name}-", suffix=".log")
        stdout = log_file
        stderr = subprocess.STDOUT
    popen_kwargs = dict(
        cwd=process_spec.script_path.parent,
        env=child_env,
        stdout=stdout,
        stderr=stderr,
    )
    # On Windows, keep background workers (captured output) from each popping a
    # console window when the launcher itself runs under pythonw. Added only on
    # Windows so the POSIX call stays unchanged. Debug passthrough keeps the
    # inherited console.
    if os.name == "nt" and not passthrough_output:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        if creationflags:
            popen_kwargs["creationflags"] = creationflags
    if os.name == "nt" and process_spec.name in PRIORITY_CLASS_NAMES:
        popen_kwargs["creationflags"] = (popen_kwargs.get("creationflags", 0)
                                         | getattr(subprocess, PRIORITY_CLASS_NAMES[process_spec.name], 0))
    command = ([str(process_spec.python_executable)] if process_spec.native
               else [str(process_spec.python_executable), str(process_spec.script_path)])
    process = subprocess.Popen(
        [*command, *process_spec.args],
        **popen_kwargs,
    )
    # Ends with this process even if it crashes or is killed (Windows only).
    child_job.assign(process)
    if announce_start:
        print(
            f"Started {process_spec.name} with {process_spec.python_executable} "
            f"(pid {process.pid})"
        )
    return process, log_file


# Receivers rf_backend.exe cannot run (std_t98_30ch_multi_rf_backend._program_eligible says no): the planner
# is not even started for these arguments.
# (--dqpsk-rtcm, fixed targets and the all-channel scan alike, is covered: the plan's "dqpsk" block.)
_PROGRAM_EXCLUDED_ARGS = ("--diversity-config", "--replay", "--rf-remote", "--dual-demod", "--weak-demod", "--rf-serve")
PLAN_NOT_USED = 3


def rf_program_path(repo_root):
    """rf_backend.exe (core/rf/chanbank) when present and wanted (STD_T98_RF_PROGRAM=0 turns it off), else None."""
    if os.name != "nt" or os.environ.get("STD_T98_RF_PROGRAM", "1") == "0":
        return None
    program = Path(repo_root) / "core" / "rf" / "chanbank" / "rf_backend.exe"
    return program if program.is_file() else None


class DeferredBackend:
    """The RF backend, as the supervisor holds it (a subprocess.Popen look-alike).

    First a short Python run builds the receiver and writes the pipeline plan (``--write-plan``: the radio is
    opened, set up and closed again, the filters designed). When that says the program covers the receiver,
    rf_backend.exe is started in its place with the plan, and no Python process stays resident while the
    receiver runs; when it does not (exit 3), or the program is missing, the Python backend starts as before.
    The supervisor's poll loop drives it, so starting does not wait for the plan."""

    def __init__(self, spec, program, status_socket, passthrough_output=False, on_started=None):
        self.spec, self.program, self.status_socket = spec, program, status_socket
        self.passthrough_output, self.on_started = passthrough_output, on_started
        self.plan_path = Path(tempfile.gettempdir()) / f"std-t98-rf-plan-{os.getpid()}-{id(self) & 0xffff:04x}.json"
        planner_spec = replace(spec, name="backend-plan", args=(*spec.args, "--write-plan", str(self.plan_path)))
        self._planner, self._planner_log = _spawn_process(planner_spec, passthrough_output=passthrough_output)
        self._process = None
        self._failure = None
        self.log_file = self._planner_log

    @property
    def pid(self):
        return (self._process or self._planner).pid

    def _control_arguments(self):
        args = list(self.spec.args)
        found = ["--control-socket", args[args.index("--control-socket") + 1]] if "--control-socket" in args[:-1] else []
        if "--rf-stop-file" in args[:-1]:   # the graceful stop (DQPSK sessions close their files): the program reads it too
            found += ["--stop-file", args[args.index("--rf-stop-file") + 1]]
        return found

    def _start_real(self, planner_code):
        if planner_code == 0:
            library = Path(self.spec.python_executable).resolve().parent / "Library" / "bin"   # FFTW, librtlsdr
            program_spec = ProcessSpec(
                "backend", self.program, self.program, native=True,
                args=("--plan", str(self.plan_path), "--delete-plan", "--radio", "--status-socket",
                      self.status_socket, *self._control_arguments()),
                environment=(*self.spec.environment,
                             ("PATH", f"{library}{os.pathsep}{os.environ.get('PATH', '')}")))
            self._process, self.log_file = _spawn_process(program_spec, passthrough_output=self.passthrough_output)
        elif planner_code == PLAN_NOT_USED:
            self._process, self.log_file = _spawn_process(self.spec, passthrough_output=self.passthrough_output)
        else:
            self._failure = planner_code
            self.log_file = self._planner_log
            return
        if self.on_started is not None:
            self.on_started(self)

    def poll(self):
        if self._process is None and self._failure is None:
            code = self._planner.poll()
            if code is None:
                return None
            self._start_real(code)
        if self._process is None:
            return self._failure
        return self._process.poll()

    def _live(self):
        return self._process if self._process is not None else self._planner

    def terminate(self):
        self._live().terminate()
        self._failure = self._failure if self._failure is not None else 0   # nothing to start after this
        try:
            self.plan_path.unlink()
        except OSError:
            pass

    def kill(self):
        self._live().kill()

    def send_signal(self, signal_number):
        self._live().send_signal(signal_number)

    def wait(self, timeout=None):
        return self._live().wait(timeout)


def _tail_log(log_file, max_lines=8):
    """Last few non-empty lines of a captured child log, for a crash message."""
    if log_file is None:
        return ""
    try:
        log_file.flush()
        log_file.seek(0)
        lines = [line.rstrip() for line in log_file if line.strip()]
    except Exception:
        return ""
    return "\n".join(lines[-max_lines:])


def _apply_status_payload(channels, source, channel_id, payload_dict):
    if payload_dict.get("event") != "channel_state":
        return False

    channel = channels.setdefault(channel_id, ChannelView(channel_id=channel_id))
    changed = False

    if source == STATUS_SOURCE_PROTOCOL:
        for field_name, payload_key in (
            ("rx_status", "rx_status"),
            ("protocol_status", "protocol_status"),
            ("csm", "csm"),
            ("sacch", "sacch"),
            ("protocol_debug", "protocol_debug"),
        ):
            new_value = payload_dict.get(payload_key, getattr(channel, field_name))
            if getattr(channel, field_name) != new_value:
                setattr(channel, field_name, new_value)
                changed = True

        if channel.rx_status == "CLOSE" or channel.protocol_status in ("Idle", "Sync Burst"):
            if channel.audio_status != "Idle":
                channel.audio_status = "Idle"
                changed = True
            if channel.secret_status != "Idle":
                channel.secret_status = "Idle"
                changed = True
    elif source == STATUS_SOURCE_AUDIO:
        if "reception_quality" in payload_dict:
            snapshot = validated_snapshot(payload_dict["reception_quality"])
            if snapshot is not None:
                previous = channel.reception_quality
                if previous is None or snapshot["updated"] >= previous["updated"]:
                    channel.reception_quality = snapshot
                    changed = True
        if "playback_active" in payload_dict:
            channel.playback_active = bool(payload_dict["playback_active"])
            channel.playback_updated_at = time.monotonic()
            changed = True
        if "crc_percent" in payload_dict:
            value = payload_dict["crc_percent"]
            channel.crc_percent = None if value is None else max(0.0, min(100.0, float(value)))
            changed = True
        new_audio_status = payload_dict.get("audio_status", channel.audio_status)
        if channel.audio_status != new_audio_status:
            channel.audio_status = new_audio_status
            changed = True

        new_audio_debug = payload_dict.get("audio_debug", channel.audio_debug)
        if channel.audio_debug != new_audio_debug:
            channel.audio_debug = new_audio_debug
            changed = True

        new_secret_status = payload_dict.get("secret_status", channel.secret_status)
        if channel.secret_status != new_secret_status:
            channel.secret_status = new_secret_status
            changed = True

        new_secret_key = payload_dict.get("secret_key", channel.secret_key)
        if channel.secret_key != new_secret_key:
            channel.secret_key = new_secret_key
            changed = True
    elif source == STATUS_SOURCE_SECRET:
        new_secret_status = payload_dict.get("secret_status", channel.secret_status)
        if channel.secret_status != new_secret_status:
            channel.secret_status = new_secret_status
            changed = True

        new_secret_key = payload_dict.get("secret_key", channel.secret_key)
        if channel.secret_key != new_secret_key:
            channel.secret_key = new_secret_key
            changed = True

        new_secret_cache_keys = tuple(payload_dict.get("secret_cache_keys", channel.secret_cache_keys))
        if channel.secret_cache_keys != new_secret_cache_keys:
            channel.secret_cache_keys = new_secret_cache_keys
            changed = True
    elif source == STATUS_SOURCE_RF:
        new_rf_debug = payload_dict.get("rf_debug", channel.rf_debug)
        if channel.rf_debug != new_rf_debug:
            channel.rf_debug = new_rf_debug
            changed = True

    if changed:
        channel.last_update = time.time()
    return changed


def _apply_service_payload(process_views_by_name, source, payload_dict):
    if payload_dict.get("event") != "service_metrics":
        return False

    process_name = SOURCE_PROCESS_NAMES.get(source)
    if process_name is None:
        return False

    process_view = process_views_by_name.get(process_name)
    if process_view is None:
        return False

    summary = payload_dict.get("summary", "")
    if process_view.detail == summary:
        return False

    process_view.detail = summary
    return True


class StatusAggregator:
    """Owns the shared channel / process state and folds status packets into it.

    Both front-ends read ``channels`` and ``process_views`` to render; both feed
    decoded StatusPackets through ``apply_packet``. Keeping the mutation in one
    place is what lets the GUI and the terminal show identical state.
    """

    def __init__(self):
        self.channels: dict[int, ChannelView] = {}
        self.hackrf_gain = None
        self.gain_state = None   # RF backend's level / gain / auto-gain decision, once a second
        self.eye = {}            # アイパターン: channel index -> (serial, newest {"eye": ...} payload)
        self.eye_serial = 0      # counts eye payloads, so the window takes only new ones
        self.rf_network = None
        self.spectrum = None
        self.freq_error = None
        self.dqpsk = {}
        self.unknown_signals = {}      # channel id -> dB above the floor (core.rf.unknown_signals)
        self.unknown_signals_at = 0.0
        self.timing = {}               # process name -> (received monotonic, stall_probe report)
        self.iq_capture = None         # 受信信号の記録: {"state": requested/recording/done, "path", ...}
        self.process_views: list[ProcessView] = []
        self._process_views_by_name: dict[str, ProcessView] = {}

    def set_process_views(self, process_views):
        self.process_views = list(process_views)
        self._process_views_by_name = {view.name: view for view in self.process_views}

    def apply_packet(self, packet) -> bool:
        payload_dict = packet.to_dict()
        if packet.source == STATUS_SOURCE_RF and isinstance(payload_dict.get('dqpsk'), dict):
            state = payload_dict['dqpsk']
            frequency = state.get('frequency_hz')
            if isinstance(frequency, (int, float)) and frequency > 0:
                self.dqpsk[frequency] = state
                return True
            return False
        if packet.source == STATUS_SOURCE_RF and packet.channel_id == 0 and isinstance(payload_dict.get("iq_capture"), dict):
            self.iq_capture = payload_dict["iq_capture"]
            return True
        if packet.channel_id == 0 and isinstance(payload_dict.get("timing"), dict):
            # 処理状況モニタ: where each service stalled in the last second (core/pipeline/stall_probe.py).
            name = SOURCE_PROCESS_NAMES.get(packet.source)
            if name:
                self.timing[name] = (time.monotonic(), payload_dict["timing"])
            return False
        if packet.source == STATUS_SOURCE_RF and packet.channel_id == 0 and isinstance(payload_dict.get("spectrum"), dict):
            # Rendering only; does not change channel or process state.
            self.spectrum = payload_dict["spectrum"]
            return False
        if packet.source == STATUS_SOURCE_RF and packet.channel_id == 0 and isinstance(payload_dict.get("unknown_signals"), dict):
            # Rendering only (the waterfall's "?"): channel id -> dB above the noise floor.
            marked = {}
            for key, value in payload_dict["unknown_signals"].items():
                try:
                    marked[int(key)] = float(value)
                except (TypeError, ValueError):
                    continue
            self.unknown_signals = marked
            self.unknown_signals_at = time.monotonic()
            return False
        if packet.source == STATUS_SOURCE_RF and packet.channel_id == 0 and isinstance(payload_dict.get("rf_network"), dict):
            self.rf_network = payload_dict["rf_network"]
            return True
        if packet.source == STATUS_SOURCE_RF and packet.channel_id == 0 and isinstance(payload_dict.get("freq_error"), dict):
            state = payload_dict["freq_error"]
            numbers = ("estimate_hz", "applied_hz", "suggested_hz", "spread_hz", "channels", "samples")
            if not all(isinstance(state.get(key), (int, float)) and not isinstance(state.get(key), bool) for key in numbers):
                return False
            changed = state != self.freq_error
            self.freq_error = state
            return changed
        if packet.source == STATUS_SOURCE_RF and isinstance(payload_dict.get("eye"), dict):
            # アイパターン: kept per channel for the window that draws it (it validates them).
            self.eye_serial += 1
            self.eye[packet.channel_id] = (self.eye_serial, payload_dict["eye"])
            return False
        if packet.source == STATUS_SOURCE_RF and packet.channel_id == 0 and isinstance(payload_dict.get("gain_state"), dict):
            changed = payload_dict["gain_state"] != self.gain_state
            self.gain_state = payload_dict["gain_state"]   # checked by the window that draws it
            return changed
        if packet.source == STATUS_SOURCE_RF and packet.channel_id == 0 and isinstance(payload_dict.get("hackrf_gain"), dict):
            from core.rf.hackrf_gain import HackRFGains
            state = payload_dict["hackrf_gain"]
            try:
                HackRFGains(state.get("lna_gain"), state.get("vga_gain"), state.get("amp"))
                if not isinstance(state.get("auto"), bool):
                    raise ValueError("Invalid auto gain mode")
            except ValueError:
                return False
            changed = state != self.hackrf_gain
            self.hackrf_gain = state
            return changed
        changed = _apply_service_payload(self._process_views_by_name, packet.source, payload_dict)
        changed = _apply_status_payload(self.channels, packet.source, packet.channel_id, payload_dict) or changed
        return changed


class StackSupervisor:
    """Lifecycle of the split stack, independent of how it is rendered.

    Usage is the same from either front-end::

        supervisor = StackSupervisor(repo_root, ...)
        supervisor.resolve()          # locate interpreters, build specs
        supervisor.start()            # bind status socket, spawn children
        while supervisor.exit_message is None:
            supervisor.poll(timeout_ms)   # drain socket, watch for exits
            render(supervisor.process_views, supervisor.channels)
        supervisor.stop()

    The terminal launcher drives ``poll`` from a blocking while loop; the GUI
    drives it from a QTimer with ``timeout_ms=0`` so the event loop never stalls.
    """

    def __init__(
        self,
        repo_root,
        *,
        services_only=False,
        backend_args=(),
        service_python=None,
        backend_python=None,
        passthrough_output=False,
        channel_count=30,
        no_secret=False,
        audio_args=(),
        rf_mode="local",
        rf_token="",
    ):
        self.repo_root = Path(repo_root)
        self.services_only = services_only
        self.backend_args = tuple(backend_args)
        self.audio_args = tuple(audio_args)
        if rf_mode not in ("local", "client", "server"):
            raise ValueError("Invalid RF mode")
        if services_only and rf_mode != "local":
            raise ValueError("IP client/server requires a managed RF backend")
        self.rf_mode = rf_mode
        self.rf_token = rf_token
        self.service_python_override = service_python
        self.backend_python_override = backend_python
        self.passthrough_output = passthrough_output
        self.channel_count = channel_count
        # Secret (privacy-key) decode needs onnxruntime. It is optional:
        # when disabled here or when the interpreter lacks onnxruntime, the
        # secret service is simply not spawned and audio plays clear voice only.
        self.no_secret = no_secret
        self.include_secret = False

        self.service_python: Path | None = None
        self.backend_python: Path | None = None
        self.status_socket_path: str | None = None
        self.control_socket_path: str | None = None
        self.process_specs: list[ProcessSpec] = []

        self.aggregator = StatusAggregator()
        self._status_receiver = None
        self._control_server = None
        self._processes: list[tuple[str, subprocess.Popen]] = []
        self._process_logs: dict[str, object] = {}
        self.exit_code = 0
        self.exit_message: str | None = None
        self._started = False
        self._audio_stop_directory = None
        self._rf_ipc_directory = None
        self._rf_ipc_environment = {}
        self._last_report = {}       # process name -> monotonic time of its last status packet

    @property
    def mode_label(self) -> str:
        if self.rf_mode != "local":
            return f"rf-{self.rf_mode}"
        return "services-only" if self.services_only else "full-stack"

    @property
    def channels(self):
        return self.aggregator.channels

    @property
    def process_views(self):
        return self.aggregator.process_views

    @property
    def process_pids(self):
        """{process name: pid} of the running children (for CPU sampling)."""
        return {name: process.pid for name, process in self._processes}

    def _service_python_search(self):
        """(override, candidates, import checks) for the protocol/audio services."""
        return (self.service_python_override or os.environ.get("STD_T98_SERVICE_PYTHON"),
                [sys.executable, *_bundled_python_candidates(self.repo_root), self.repo_root / "env/bin/python",
                 shutil.which("python3"), shutil.which("python"), "/usr/bin/python"],
                BACKEND_IMPORT_CHECKS if self.rf_mode == "server" else SERVICE_IMPORT_CHECKS)

    def _backend_python_search(self):
        """(override, candidates, import checks) for the RF backend."""
        return (self.backend_python_override or os.environ.get("STD_T98_BACKEND_PYTHON"),
                [sys.executable, *_bundled_python_candidates(self.repo_root),
                 shutil.which("python3"), shutil.which("python"), "/usr/bin/python"],
                BACKEND_IMPORT_CHECKS)

    def resolve(self):
        """Locate interpreters and build the process specs and initial views.

        Raises RuntimeError if a required interpreter cannot be found, matching
        the launcher's previous behaviour of failing before anything is spawned.
        """
        override, candidates, checks = self._service_python_search()
        self.service_python = _resolve_python(
            override=override, candidate_paths=candidates, import_checks=checks,
            role_name="RF server" if self.rf_mode == "server" else "protocol/audio services",
        )

        # Secret (privacy-key) decode is optional. It is on by default
        # (onnxruntime required); the launcher/run.bat passes no_secret=True when
        # onnxruntime is absent, so a lighter install still plays clear voice.
        # The distribution ships without models/secret_voice, so a missing
        # model is treated the same way: run without the secret service.
        self.include_secret = (not self.no_secret and self.rf_mode != "server"
                               and secret_models_present(self.repo_root))

        if not self.services_only:
            override, candidates, checks = self._backend_python_search()
            self.backend_python = _resolve_python(
                override=override, candidate_paths=candidates, import_checks=checks, role_name="RF backend",
            )

        self.status_socket_path = resolve_status_socket_path(channel_count=self.channel_count)
        self.control_socket_path = (
            None if self.services_only else resolve_control_socket_path()
        )
        if self.rf_mode != "local":
            # Keep a server and clients on the same PC from sharing local IPC.
            if not self._rf_ipc_environment:
                names = ("FRAME", "VOICE", "STATUS", "SECRET_REQUEST", "SECRET_RESULT", "CONTROL")
                if os.name == "nt" or os.environ.get("STD_T98_IPC", "").lower() == "tcp":
                    reservations = []
                    try:
                        for name in names:
                            listener = socket.socket()
                            reservations.append(listener)
                            listener.bind(("127.0.0.1", 0))
                            self._rf_ipc_environment[f"STD_T98_MULTI_{name}_SOCKET"] = f"127.0.0.1:{listener.getsockname()[1]}"
                    finally:
                        for listener in reservations:
                            listener.close()
                else:
                    self._rf_ipc_directory = tempfile.TemporaryDirectory(prefix="t98-rf-")
                    self._rf_ipc_environment = {f"STD_T98_MULTI_{name}_SOCKET":
                        str(Path(self._rf_ipc_directory.name) / f"{name.lower()}.sock") for name in names}
            self.status_socket_path = self._rf_ipc_environment["STD_T98_MULTI_STATUS_SOCKET"]
            self.control_socket_path = self._rf_ipc_environment["STD_T98_MULTI_CONTROL_SOCKET"]

        self.process_specs = build_process_specs(
            repo_root=self.repo_root,
            service_python=self.service_python,
            status_socket_path=self.status_socket_path,
            backend_python=self.backend_python,
            include_backend=not self.services_only,
            backend_args=self.backend_args,
            control_socket_path=self.control_socket_path,
            include_secret=self.include_secret,
            audio_args=self.audio_args,
        )
        if self.rf_mode == "server":
            self.process_specs = [ProcessSpec("backend", self.backend_python,
                self.repo_root / "std_t98_rf_server.py",
                (*self.backend_args, "--status-socket", self.status_socket_path,
                 "--control-socket", self.control_socket_path))]
        if self.rf_mode != "local":
            from core.rf.remote_iq import require_token, TOKEN_ENV
            require_token(self.rf_token)
            self.process_specs = [replace(spec, environment=tuple(self._rf_ipc_environment.items()) +
                                  (((TOKEN_ENV, self.rf_token),) if spec.name == "backend" else ()))
                                  for spec in self.process_specs]

        self.aggregator.set_process_views([
            ProcessView(
                name=spec.name,
                python_executable=str(spec.python_executable),
                script_name=spec.script_path.name,
            )
            for spec in self.process_specs
        ])
        return self.process_specs

    def dry_run_lines(self) -> list[str]:
        if not self.process_specs:
            self.resolve()
        lines = []
        for spec in self.process_specs:
            extra = " ".join(spec.args)
            if extra:
                lines.append(f"{spec.name}: {spec.python_executable} {spec.script_path} {extra}")
            else:
                lines.append(f"{spec.name}: {spec.python_executable} {spec.script_path}")
        return lines

    def start(self):
        if self._started:
            return
        if not self.process_specs:
            self.resolve()
        self._audio_stop_directory = tempfile.TemporaryDirectory(prefix="std-t98-audio-stop-")
        marker = str(Path(self._audio_stop_directory.name) / "stop")
        rf_args = ("--rf-args-json",json.dumps(self.backend_args)) if not self.services_only else ()
        self.process_specs = [replace(spec, args=(*spec.args, "--stop-file", marker, *rf_args))
                              if spec.name == "audio" else spec for spec in self.process_specs]
        if '--dqpsk-rtcm' in self.backend_args and self.rf_mode != 'server':
            self.process_specs = [replace(spec, args=(*spec.args, '--rf-stop-file', marker))
                                  if spec.name == 'backend' else spec for spec in self.process_specs]

        self._status_receiver = UdsSeqpacketReceiver(self.status_socket_path)
        if self.control_socket_path:
            self._control_server = UdsSeqpacketServer(self.control_socket_path)

        for spec in self.process_specs:
            program = (rf_program_path(self.repo_root) if spec.name == "backend" and not spec.native
                       and self.rf_mode == "local" and spec.script_path.name == "std_t98_30ch_multi_rf_backend.py"
                       and not any(argument in spec.args for argument in _PROGRAM_EXCLUDED_ARGS) else None)
            if program is not None:
                def started(deferred, name=spec.name):   # rf_backend.exe (or the Python backend) is up: its log, its pid
                    self._process_logs[name] = deferred.log_file
                    view = self.aggregator._process_views_by_name.get(name)
                    if view is not None:
                        view.pid = deferred.pid
                    _write_pid_file(self._processes)
                process = DeferredBackend(spec, program, self.status_socket_path,
                                          passthrough_output=self.passthrough_output, on_started=started)
                log_file = process.log_file
            else:
                process, log_file = _spawn_process(
                    spec,
                    passthrough_output=self.passthrough_output,
                    announce_start=False,
                )
            self._processes.append((spec.name, process))
            self._process_logs[spec.name] = log_file
            process_view = self.aggregator._process_views_by_name[spec.name]
            process_view.pid = process.pid
            # STARTING until the process actually reports in over the status
            # socket -- for the backend that means the SDR is open and the
            # flowgraph is pulling samples, not just that the OS process
            # exists. A slow/contended device bring-up (e.g. a B210 on USB2
            # competing with the secret service's model load) can leave the
            # process alive but silent for a while; a bare "RUNNING" badge
            # would hide exactly that.
            process_view.state = "STARTING"
        _write_pid_file(self._processes)
        self._start_housekeeping()

        self._started = True

    def _start_housekeeping(self):
        """Tidy old leftovers (.pending calls, %TEMP% files, oversized logs) without delaying the start."""
        args = list(self.audio_args)
        data_dir = args[args.index("--record-dir") + 1] if "--record-dir" in args[:-1] else None

        def run():
            from core.pipeline.housekeeping import tidy
            tidy(data_dir)
        threading.Thread(target=run, name="housekeeping", daemon=True).start()

    def poll(self, timeout_ms=100) -> bool:
        """Drain the status socket and check the children once.

        Returns True if the rendered state changed. Sets ``exit_message`` and
        ``exit_code`` when a child exits; the caller should stop looping then.
        """
        if not self._started:
            return False

        changed = False

        payload = self._status_receiver.recv(timeout_ms=timeout_ms)
        while payload is not None:
            stream_recorder.record(stream_recorder.SERVICE_STATUS, payload)   # opt-in (STD_T98_STREAM_RECORD)
            packet = StatusPacket.decode(payload)
            changed = self.aggregator.apply_packet(packet) or changed

            # Any status packet at all proves this process has gotten far
            # enough to report in (for the backend, that its status publisher
            # is running inside a live work() call -- i.e. actually streaming).
            name = SOURCE_PROCESS_NAMES.get(packet.source)
            process_view = self.aggregator._process_views_by_name.get(name)
            if process_view is not None:
                self._last_report[name] = time.monotonic()
                if process_view.state in ("STARTING", "STALLED"):
                    process_view.state = "RUNNING"
                    process_view.silent_seconds = 0.0
                    changed = True

            payload = self._status_receiver.recv(timeout_ms=0)

        changed = self._check_stalls(time.monotonic()) or changed

        for name, process in self._processes:
            return_code = process.poll()
            process_view = self.aggregator._process_views_by_name[name]
            if return_code is not None:
                process_view.state = "EXITED"
                self.exit_code = return_code or 1
                self.exit_message = f"{name} service exited with status {return_code}"
                tail = _tail_log(self._process_logs.get(name))
                if tail:
                    self.exit_message += f"\n{tail}"
                changed = True
                break

        return changed

    def _check_stalls(self, now) -> bool:
        """A live RF process that stops reporting has a stopped flowgraph.

        Its status reports come from inside the running graph (spectrum ~8/s,
        sync statistics 1/s, IP delivery state 0.5-1/s), so silence means no
        samples are being processed even though the process is alive.
        """
        changed = False
        for name in STALL_WATCHED_PROCESSES:
            process_view = self.aggregator._process_views_by_name.get(name)
            last = self._last_report.get(name)
            if process_view is None or last is None or process_view.state not in ("RUNNING", "STALLED"):
                continue
            silent = now - last
            if silent >= STALL_SECONDS:
                if process_view.state != "STALLED" or int(silent) != int(process_view.silent_seconds):
                    changed = True
                process_view.state = "STALLED"
                process_view.silent_seconds = silent
        return changed

    def set_squelch(self, threshold_db: float) -> bool:
        """Push a live squelch threshold to the running backend, if any.

        Returns False harmlessly if there is no managed backend or it has not
        connected to the control socket yet (e.g. services-only mode, or the
        stack was just started).
        """
        if self._control_server is None:
            return False
        return self._control_server.send(ControlSquelchPacket(threshold_db=threshold_db).encode())

    def set_gain(self, auto: bool, gain_db: float, hardware_agc: bool = True) -> bool:
        if self._control_server is None:
            return False
        return self._control_server.send(ControlGainPacket(auto, gain_db, hardware_agc).encode())

    def set_auto_gain_options(self, call_hold: bool, max_gain_db: float) -> bool:
        """通話中は上げない / 上限ゲイン (0 = none) for the backend's software auto gain."""
        if self._control_server is None:
            return False
        from ipc.message_schema import ControlAutoGainPacket
        return self._control_server.send(ControlAutoGainPacket(bool(call_hold), float(max_gain_db)).encode())

    def set_call_channels(self, frequencies, only: bool) -> bool:
        """Channels that count as a call for 通話中は上げない (see ControlCallChannelsPacket)."""
        if self._control_server is None:
            return False
        from ipc.message_schema import ControlCallChannelsPacket
        return self._control_server.send(ControlCallChannelsPacket(tuple(frequencies), bool(only)).encode())

    def set_eye_channels(self, channels, include_idle: bool = False) -> bool:
        """アイパターン: which channel indices the backend draws (see ControlEyeChannelsPacket)."""
        if self._control_server is None:
            return False
        from ipc.message_schema import ControlEyeChannelsPacket
        return self._control_server.send(ControlEyeChannelsPacket(tuple(channels), bool(include_idle)).encode())

    def set_hackrf_gain(self, auto: bool, lna_gain: int, vga_gain: int, amp: bool) -> bool:
        if self._control_server is None:
            return False
        return self._control_server.send(ControlHackRFGainPacket(auto, lna_gain, vga_gain, amp).encode())

    def set_correct_iq(self, enabled: bool) -> bool:
        if self._control_server is None:
            return False
        return self._control_server.send(ControlCorrectIQPacket(bool(enabled)).encode())

    def set_freq_auto(self, enabled: bool) -> bool:
        if self._control_server is None:
            return False
        return self._control_server.send(ControlFreqAutoPacket(bool(enabled)).encode())

    def capture_iq(self, path, seconds: float) -> bool:
        """Ask the RF backend to record ``seconds`` of its channelizer input to ``path``."""
        if self._control_server is None:
            return False
        from ipc.message_schema import ControlIqCapturePacket
        self.aggregator.iq_capture = {"state": "requested", "path": str(path), "seconds": float(seconds)}
        return self._control_server.send(ControlIqCapturePacket(float(seconds), str(path)).encode())

    def set_band(self, center_hz: float, num_channels: int, backend_args) -> bool:
        """Retune the running backend to another band of the same geometry.

        ``backend_args`` (the start arguments with the new ``--band``) replace
        the recorded ones on success. Channel state of the old band is dropped.
        """
        if self._control_server is None:
            return False
        if not self._control_server.send(ControlBandPacket(center_hz, num_channels).encode()):
            return False
        self.backend_args = tuple(backend_args)
        self.aggregator.channels.clear()
        self.aggregator.freq_error = None
        self.aggregator.unknown_signals = {}
        return True

    def stop(self):
        # Drain voice recordings and patch WAV headers before Windows terminates
        # the other children. A stalled audio service still has a bounded stop.
        if self._audio_stop_directory is not None:
            (Path(self._audio_stop_directory.name) / "stop").touch()
            for name, process in self._processes:
                if (name == "audio" or name == "backend" and "--dqpsk-rtcm" in self.backend_args) and process.poll() is None:
                    try:
                        process.wait(timeout=10 if name == "backend" else AUDIO_STOP_TIMEOUT)
                    except subprocess.TimeoutExpired:
                        pass
        if self._status_receiver is not None:
            self._status_receiver.close()
            self._status_receiver = None
        if self._control_server is not None:
            self._control_server.close()
            self._control_server = None
        _terminate_processes([process for _, process in self._processes])
        self._processes = []
        self._started = False
        self._last_report = {}
        if self._audio_stop_directory is not None:
            self._audio_stop_directory.cleanup()
            self._audio_stop_directory = None
        if self._rf_ipc_directory is not None:
            self._rf_ipc_directory.cleanup()
            self._rf_ipc_directory = None
        if self.rf_mode != "local":
            self._rf_ipc_environment = {}
            self.process_specs = []
