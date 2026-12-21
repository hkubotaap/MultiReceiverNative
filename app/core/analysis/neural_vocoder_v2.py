# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Neural vocoder v2 (ambe_ai): the v1 frozen estimators feeding a causal neural vocoder, in a separate worker.

Same method family as neural-gpu (INFO49 -> features -> waveform) with the DSP synthesis replaced by a
small causal neural vocoder (ambe_ai research/neural_vocoder). Strictly causal, no future frame; the model
has a 288-sample (36 ms) algorithmic delay. Offline (comparison) use is fast; one-frame-at-a-time live
decoding is too slow to guarantee 20 ms per frame, so the codec is comparison-only.
AMBE_AI_ROOT overrides the project location (development). Availability never starts inference.
"""
import atexit
import json
import os
from pathlib import Path
import threading

from core.analysis import neural_vocoder as transport

ACTIONS = transport.ACTIONS
to_pcm16 = transport.to_pcm16
SELECTION = "tmp/neural_vocoder_20261118/selection_v2.json"
WORKER = Path(__file__).with_name("neural_vocoder_v2_worker.py")
PACKAGE_NAME = 'ambe_ai'
SOURCES = ("research/neural_vocoder/streaming.py", "research/neural_vocoder/vocoder.py",
           "research/table_free_decoder/excitation.py", "research/table_free_decoder/model.py",
           "research/table_free_decoder/synth.py", "research/table_free_decoder/features.py")
MODEL_KEYS = ("base", "envelope", "voice", "vocoder")


def project_root():
    return transport.project_root()


def selection_path():
    return project_root() / (os.environ.get("AMBE_AI_V2_SELECTION") or SELECTION)


def read_selection(path):
    """The frozen v2 selection: four model paths, each checked against its recorded hash."""
    selection = json.loads(Path(path).read_text(encoding="utf-8"))
    if selection.get("architecture") != "neural-vocoder-v2":
        raise ValueError("選択済みモデルがneural-vocoder-v2の構成ではありません。")
    root = project_root()
    files = {name: root / selection[name] for name in MODEL_KEYS}
    for name, file in files.items():
        if not file.is_file():
            raise FileNotFoundError(f"モデルがありません: {selection[name]}")
        expected = selection.get(f"{name}_sha256")
        if expected and transport._sha256(file) != expected:
            raise ValueError(f"{name}モデルのハッシュが選択済み構成と一致しません。")
    for relative in SOURCES:
        if not (root / relative).is_file():
            raise FileNotFoundError(f"ambe_aiの実装がありません: {relative}")
    return selection, files


def bundle_files():
    selection, files = read_selection(selection_path())
    return [selection_path(), *files.values(), *(project_root() / relative for relative in SOURCES)]


def status():
    """(error or None, provenance) from the files alone."""
    root = project_root()
    provenance = {"profile": "AMBE-AI-NEURAL-VOCODER-V2", "ambe_ai_root": str(root), "future_frames": 0,
                  "sample_rate": 8000, "samples_per_frame": 160}
    try:
        path = selection_path()
        if not path.is_file():
            raise FileNotFoundError(f"ambe_aiのv2選択済みモデルがありません: {path}")
        selection, files = read_selection(path)
        provenance.update(selection=str(path.relative_to(root)) if path.is_relative_to(root) else str(path),
                          selection_sha256=transport._sha256(path), frozen_at=selection.get("frozen_at"),
                          delay_samples=selection.get("delay_samples"), evaluation=selection.get("evaluation"),
                          models_sha256={name: transport._sha256(file) for name, file in files.items()},
                          source_sha256={relative: transport._sha256(root / relative) for relative in SOURCES})
        if transport.python_command() is None:
            raise FileNotFoundError("CUDA版PyTorchのPythonが見つかりません（DCR_NEURAL_PYTHONで指定できます）。")
        provenance["python"] = " ".join(transport.python_command())
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return str(exc), provenance
    return None, provenance


class Worker(transport.Worker):
    def __init__(self, command=None, root=None, script=None, selection=None, device=None):
        policy = device or os.environ.get("DCR_AMBE_DEVICE", "auto")
        options = dict(root=root or project_root(), script=script or WORKER, selection=selection or selection_path())
        if command is None:
            from core.analysis.ncd_stream import choose_runtime
            command, target = choose_runtime(policy)
            fallback = None
            try:
                super().__init__(command=command, worker_args=("--device", target), **options)
            except (transport.WorkerError, OSError) as exc:
                if policy != "auto" or target == "cpu":
                    raise
                fallback = str(exc)
                command = transport.python_command()
                super().__init__(command=command, worker_args=("--device", "cpu"), **options)
            if fallback:
                self.info["fallback_reason"] = fallback
        else:
            super().__init__(command=command, worker_args=("--device", policy), **options)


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
