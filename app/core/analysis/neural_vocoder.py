# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""The ambe_ai neural AMBE+2 vocoder (GPU) as a comparison codec, run in a separate worker process.

The selected inference code and models live in vocoders/ambe_ai. AMBE_AI_ROOT
overrides that location for development. CPU uses the bundled Python; GPU uses
a CUDA-capable Python when available. Availability never starts inference.
"""
import atexit
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import threading

import numpy as np

DISTRIBUTION = Path(__file__).resolve().parents[3]
WORKER = Path(__file__).with_name("neural_vocoder_worker.py")
# The latest evaluated model (ambe_ai VOCODER_HANDOFF.md): base, envelope and voice used as one set.
SELECTION = "tmp/human_speech_20261108/training_gpu/frozen_selection.json"
START_TIMEOUT_SECONDS = 120
MAX_REQUEST_FRAMES = 4096      # = the worker's limit per chunked request
VOICE, ZERO, UNSUPPORTED, FAILED = 0, 1, 2, 3
ACTIONS = {VOICE: "VOICE", ZERO: "SILENCE", UNSUPPORTED: "UNSUPPORTED", FAILED: "ERROR"}


def project_root():
    from core.audio.vocoder_paths import project_root as resolve_root
    return resolve_root('ambe_ai', 'AMBE_AI_ROOT', 'ambe_ai')


def python_command():
    """A dependable interpreter for availability; actual startup also probes CUDA runtimes."""
    chosen = os.environ.get("DCR_NEURAL_PYTHON")
    if chosen:
        return [chosen]
    from core.audio.vocoder_paths import bundled_python
    bundled = bundled_python()
    if bundled is not None:
        return [str(bundled)]
    launcher = shutil.which("py")
    return [launcher, "-3.12"] if launcher else None


PACKAGE_NAME = 'ambe_ai'


def bundle_files():
    return [selection_path(), *read_selection(selection_path())[1].values()]


def selection_path():
    """frozen_selection.json of the model to use (AMBE_AI_SELECTION, relative to the project, overrides)."""
    return project_root() / (os.environ.get("AMBE_AI_SELECTION") or SELECTION)


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_selection(path):
    """The frozen selection: three model paths and the synthesis settings, checked against its hashes."""
    selection = json.loads(Path(path).read_text(encoding="utf-8"))
    if selection.get("architecture") != "tuned":
        raise ValueError("選択済みモデルがCUDA Graph版（tuned）の構成ではありません。")
    root = project_root()
    files = {name: root / selection[name] for name in ("base", "envelope", "voice")}
    for name, file in files.items():
        if not file.is_file():
            raise FileNotFoundError(f"モデルがありません: {selection[name]}")
        expected = selection.get(f"{name}_sha256")
        if expected and _sha256(file) != expected:
            raise ValueError(f"{name}モデルのハッシュが選択済み構成と一致しません。")
    return selection, files


def status():
    """(error or None, provenance) from the files alone."""
    root = project_root()
    provenance = {"profile": "AMBE-AI-NEURAL-GPU-CPU", "ambe_ai_root": str(root)}
    try:
        path = selection_path()
        if not path.is_file():
            raise FileNotFoundError(f"ambe_aiの選択済みモデルがありません: {path}")
        selection, files = read_selection(path)
        provenance.update(selection=str(path.relative_to(root)) if path.is_relative_to(root) else str(path),
                          selection_sha256=_sha256(path), frozen_at=selection.get("frozen_at"),
                          stop_reason=selection.get("stop_reason"), best_dev_objective=selection.get("best_dev_objective"),
                          training_manifest_sha256=selection.get("manifest_sha256"),
                          settings={"architecture": selection["architecture"], "contrast": selection.get("contrast", 0.),
                                    "voicing_scale": selection.get("voicing_scale", 2.)},
                          models_sha256={name: _sha256(file) for name, file in files.items()})
        if python_command() is None:
            raise FileNotFoundError("CUDA版PyTorchのPythonが見つかりません（DCR_NEURAL_PYTHONで指定できます）。")
        provenance["python"] = " ".join(python_command())
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return str(exc), provenance
    return None, provenance


class WorkerError(RuntimeError):
    pass


class Worker:
    """One worker process; requests are serialized (the comparison runs one codec at a time)."""
    def __init__(self, command=None, root=None, script=None, selection=None, worker_args=()):
        if command is None and script is None:
            from core.analysis.ncd_stream import choose_runtime
            command, target = choose_runtime(os.environ.get('DCR_AMBE_DEVICE', 'auto'))
            worker_args = (*worker_args, '--device', target)
        command = command or python_command()
        if command is None:
            raise WorkerError("CUDA版PyTorchのPythonが見つかりません。")
        self.log = tempfile.TemporaryFile(prefix="dcr-neural-")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.process = subprocess.Popen([*command, "-B", str(script or WORKER), "--root", str(root or project_root()),
                                         "--selection", str(selection or selection_path()), *worker_args],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log,
                                        creationflags=flags)
        self.info = self._hello()
        self.info['python'] = ' '.join(command)
        self.lock = threading.Lock()

    def _hello(self):
        timer =threading.Timer(START_TIMEOUT_SECONDS, self.process.kill)
        timer.start()
        try:
            text = self.process.stdout.readline().decode("utf-8", "replace").strip()
        finally:
            timer.cancel()
        try:
            info = json.loads(text) if text else {"error": "ワーカーが応答せずに終了しました。" + self.stderr_tail()}
        except ValueError:
            info = {"error": f"ワーカーの応答が不正です: {text[:200]}"}
        if not info.get("ready"):
            self.close()
            raise WorkerError(info.get("error") or "ワーカーを起動できません。")
        return info

    def stderr_tail(self, size=600):
        try:
            self.log.seek(0)
            return " " + self.log.read().decode("utf-8", "replace")[-size:].strip()
        except (OSError, ValueError):
            return ""

    def _read(self, size):
        if getattr(self, "request_timeout", None) is not None:
            from core.audio.worker_guard import response_deadline
            with response_deadline(self):
                return self._read_exact(size)
        return self._read_exact(size)

    def _read_exact(self, size):
        data = bytearray()
        while len(data) < size:
            block = self.process.stdout.read(size - len(data))
            if not block:
                raise WorkerError("ワーカーが終了しました。" + self.stderr_tail())
            data.extend(block)
        return bytes(data)

    def reset(self):
        with self.lock:
            self.process.stdin.write(b"R")
            self.process.stdin.flush()
            if self._read(1) != b"K":
                raise WorkerError("ワーカーの応答が不正です。")

    def decode(self, bits49):
        """49 bits (0/1) -> (float32[160] normalized to 1.0 = full scale, status)."""
        bits = bytes(bits49)
        if len(bits) != 49 or any(b > 1 for b in bits):
            raise ValueError("INFO49は0/1の49個で指定してください。")
        with self.lock:
            self.process.stdin.write(b"D" + bits)
            self.process.stdin.flush()
            reply = self._read(1 + 640)
        return np.frombuffer(reply[1:], dtype="<f4").copy(), reply[0]

    def decode_many(self, frames):
        """A run of frames in order (offline): [(float32[160], status)], many frames per GPU call.

        Same causal model and statuses as decode(); the worker processes up to MAX_REQUEST_FRAMES per
        request. Between resets a stream uses either decode() or decode_many(), not both.
        """
        data = b"".join(bytes(bits) for bits in frames)
        if len(data) != 49 * len(frames) or any(b > 1 for b in data):
            raise ValueError("INFO49は0/1の49個で指定してください。")
        results = []
        for start in range(0, len(frames), MAX_REQUEST_FRAMES):
            count = min(MAX_REQUEST_FRAMES, len(frames) - start)
            with self.lock:
                self.process.stdin.write(b"C" + struct.pack("<I", count) + data[49 * start:49 * (start + count)])
                self.process.stdin.flush()
                reply = self._read(count * (1 + 640))
            values = np.frombuffer(reply[count:], dtype="<f4").reshape(count, 160)
            results += [(values[i].copy(), reply[i]) for i in range(count)]
        return results

    def alive(self):
        return self.process.poll() is None

    def close(self):
        if self.process.poll() is None:
            try:
                self.process.stdin.write(b"Q")
                self.process.stdin.flush()
                self.process.wait(2 if getattr(self, "request_timeout", None) else 10)
            except (OSError, subprocess.TimeoutExpired):
                self.process.kill()
        self.log.close()


_shared, _shared_lock = None, threading.Lock()


def shared_worker():
    """The worker is built once (PyTorch import + CUDA Graph) and reused by later comparisons."""
    global _shared
    with _shared_lock:
        if _shared is None or not _shared.alive():
            _shared = Worker()
        return _shared


@atexit.register
def close_shared():
    global _shared
    with _shared_lock:
        if _shared is not None:
            _shared.close()
            _shared = None


def to_pcm16(values):
    """Normalized float -> PCM16 (1.0 = 32768), clipped as a PCM16 output would be."""
    return np.clip(np.round(np.asarray(values, dtype=np.float64) * 32768), -32768, 32767).astype(np.int16)
