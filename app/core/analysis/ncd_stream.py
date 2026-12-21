# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""NCD-Stream: learned-codebook streaming with automatic CUDA/CPU selection.

Weights stay in that project. Availability checks read files only; inference runs
in an isolated worker with the same INFO49/PCM protocol as the GPU vocoder.
"""
import atexit
from functools import lru_cache
import json
import os
from pathlib import Path
import sys
import threading
import shutil
import subprocess

from core.analysis import neural_vocoder as transport

ACTIONS = transport.ACTIONS
to_pcm16 = transport.to_pcm16
SELECTION = "tmp/receiver_quality_20261109/frozen_selection.json"
WORKER = Path(__file__).with_name("ncd_stream_worker.py")
CPU_SOURCES = ("compiled_receiver.py", "compiled_synth.py", "numpy_receiver.py")
GPU_SOURCES = ("graph_waveform.py", "device_waveform.py", "receiver_codebook.py")
PACKAGE_NAME = 'ambe_ai'


def bundle_files():
    _, _, files, protocol = read_selection(project_root(), selection_path())
    return [selection_path(), protocol, *files.values()]


def project_root():
    return transport.project_root()


def selection_path():
    return project_root() / (os.environ.get("AMBE_AI_NCD_SELECTION") or SELECTION)


def python_command():
    """The explicit interpreter or the dependable bundled CPU fallback; no probing here."""
    chosen = os.environ.get("DCR_NCD_PYTHON")
    if chosen:
        return [chosen]
    bundled = transport.DISTRIBUTION / "python/python.exe"
    return [str(bundled) if bundled.is_file() else sys.executable]


def device_policy(value=None):
    value = value or os.environ.get("DCR_NCD_DEVICE", "auto")
    if value not in ("auto", "cpu", "cuda"):
        raise ValueError("DCR_NCD_DEVICEはauto・cpu・cudaのいずれかで指定してください。")
    return value


def python_candidates():
    """Discover executables cheaply. Torch/CUDA probing happens only when starting a worker."""
    candidates = []
    for name in ("DCR_NCD_PYTHON", "DCR_NEURAL_PYTHON"):
        if os.environ.get(name):
            candidates.append([os.environ[name]])
    try:
        configured = json.loads((project_root() / "runtime.json").read_text(encoding="utf-8")).get("python_executable")
        if configured and Path(configured).is_file():
            candidates.append([configured])
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    if os.name == "nt":
        local = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local")))
        installed = local / "Programs/Python"
        candidates += [[str(path)] for path in sorted(installed.glob("Python*/python.exe"), reverse=True)]
    candidates += [[sys.executable], python_command()]
    launcher = shutil.which("py")
    if launcher:
        candidates.append([launcher, "-3.12"])
    return [list(command) for command in dict.fromkeys(tuple(command) for command in candidates)]


@lru_cache(maxsize=16)
def _cuda_available(command):
    try:
        result = subprocess.run([*command, "-B", "-c",
                                 "import json,torch; print(json.dumps({'cuda':torch.cuda.is_available()}))"],
                                capture_output=True, text=True, timeout=20,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return result.returncode == 0 and json.loads(result.stdout.strip().splitlines()[-1]).get("cuda") is True
    except (OSError, ValueError, IndexError, AttributeError, subprocess.TimeoutExpired):
        return False


def choose_runtime(policy):
    if policy == "cpu":
        return python_command(), "cpu"
    # An explicit NCD interpreter is a pin: let its worker inspect CUDA itself.
    if os.environ.get("DCR_NCD_PYTHON"):
        return python_command(), policy
    for command in python_candidates():
        if _cuda_available(tuple(command)):
            return command, "cuda"
    if policy == "cuda":
        raise transport.WorkerError("CUDA対応GPUとCUDA版PyTorchのPythonが見つかりません。")
    return python_command(), "cpu"


def read_selection(root, path):
    """Resolve the selected codebook and the original base/voice pairing."""
    root, path = Path(root), Path(path)
    frozen = json.loads(path.read_text(encoding="utf-8"))
    candidate = frozen["selected"]
    if candidate["kind"] != "info49_receiver_codebooks_v1":
        raise ValueError("NCD-Streamには学習済みコードブックの選択済み構成が必要です。")
    protocol_path = path.with_name("protocol.json")
    baseline = json.loads(protocol_path.read_text(encoding="utf-8"))["baseline"]
    files = {"base": root / baseline["base"], "envelope": root / candidate["checkpoint"],
             "voice": root / baseline["voice"]}
    for name, file in files.items():
        if not file.is_file():
            raise FileNotFoundError(f"NCD-Streamの{name}モデルがありません: {file}")
        expected = candidate["checkpoint_sha256"] if name == "envelope" else baseline.get(name + "_sha256")
        if expected and transport._sha256(file) != expected:
            raise ValueError(f"NCD-Streamの{name}モデルのハッシュが選択済み構成と一致しません。")
    for name in CPU_SOURCES:
        if not (root / "research/table_free_decoder" / name).is_file():
            raise FileNotFoundError(f"NCD-Streamの実装がありません: {name}")
    return frozen, candidate, files, protocol_path


def status():
    provenance = {"profile": "NCD-STREAM-AUTO-v1", "ambe_ai_root": str(project_root()),
                  "backend": "CUDA Graph / CompiledReceiver", "future_frames": 0, "sample_rate": 8000,
                  "samples_per_frame": 160}
    try:
        path = selection_path()
        frozen, selected, files, protocol = read_selection(project_root(), path)
        provenance["device_policy"] = device_policy()
        provenance.update(selection=str(path), selection_sha256=transport._sha256(path),
                          protocol_sha256=transport._sha256(protocol), frozen_at=frozen.get("frozen_at_utc"),
                          selected=selected["label"], settings={"voicing_scale": selected["voicing_scale"]},
                          models_sha256={name: transport._sha256(file) for name, file in files.items()},
                          source_sha256={name: transport._sha256(project_root() / "research/table_free_decoder" / name)
                                         for name in CPU_SOURCES + GPU_SOURCES
                                         if (project_root() / "research/table_free_decoder" / name).is_file()},
                          python=" ".join(python_command()))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return str(exc), provenance
    return None, provenance


class Worker(transport.Worker):
    def __init__(self, command=None, root=None, script=None, selection=None, device=None):
        policy = device_policy(device)
        chosen, target = (command, policy) if command else choose_runtime(policy)
        options = dict(root=root or project_root(), script=script or WORKER, selection=selection or selection_path())
        fallback_reason = None
        try:
            super().__init__(command=chosen, worker_args=("--device", target), **options)
        except (transport.WorkerError, OSError) as exc:
            if policy != "auto" or target == "cpu":
                raise
            # A fresh CPU process also survives a broken CUDA context or a GPU-runtime crash.
            fallback_reason = str(exc)
            chosen, target = python_command(), "cpu"
            super().__init__(command=chosen, worker_args=("--device", "cpu"), **options)
        self.info.update(device_policy=policy, python=" ".join(chosen))
        if fallback_reason:
            self.info["fallback_reason"] = fallback_reason


_shared, _shared_lock = None, threading.Lock()


def shared_worker():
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
