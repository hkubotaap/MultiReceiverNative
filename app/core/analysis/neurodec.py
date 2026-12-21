# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""ambe2-neurodec (tallcat4/ambe2-neurodec) as a comparison codec, run in a separate worker process.

The neural AMBE+2 2450 bps decoder is bundled as source, weights and a prebuilt reference-decoder DLL
(``vendor/codec_compare/sources/ambe2-neurodec``, GPL-3.0-or-later). PyTorch comes from the bundled Python,
or a CUDA Python found the same way as for NCD-Stream. Checking availability reads files only.
"""
import atexit
import hashlib
import json
import os
from pathlib import Path
import struct
import threading

import numpy as np

from core.analysis import ncd_stream, neural_vocoder as transport

PACKAGE_NAME = None   # Source, runtime and weights already live under app/vendor.


def bundle_files():
    return []

ACTIONS = transport.ACTIONS
to_pcm16 = transport.to_pcm16
ROOT = Path(__file__).resolve().parents[2] / "vendor/codec_compare/sources/ambe2-neurodec"
MODEL = ROOT / "models/ambe49_causal_v1.pt"
WORKER = Path(__file__).with_name("neurodec_worker.py")
MAX_RUN_FRAMES = 200000
SOURCE_FILES = ("model.py", "blip25.py", "focalnet.py", "istft.py", "excitation.py")


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def status():
    """(error or None, provenance) from the files alone."""
    provenance = {"profile": "AMBE2-NEURODEC-v1", "url": "https://github.com/tallcat4/ambe2-neurodec",
                  "commit": "f062aa698a9f78be1e24c207fd5b99461e00822c", "license": "GPL-3.0-or-later",
                  "future_frames": 1, "sample_rate": 8000, "samples_per_frame": 160}
    try:
        config = MODEL.with_suffix(".json")
        dll = ROOT / "ambe2_neurodec/_lib/blip25.dll"
        for file in (MODEL, config):
            if not file.is_file():
                raise FileNotFoundError(f"ambe2-neurodecのモデルがありません: {file.name}")
        if os.name == "nt" and not dll.is_file():
            raise FileNotFoundError("ambe2-neurodecの参照復号DLLがありません。")
        provenance.update(model=MODEL.stem, model_sha256=_sha256(MODEL), config_sha256=_sha256(config),
                          source_sha256={name: _sha256(ROOT / "ambe2_neurodec" / name) for name in SOURCE_FILES},
                          device_policy=ncd_stream.device_policy(), python=" ".join(ncd_stream.python_command()))
        if dll.is_file():
            provenance["reference_dll_sha256"] = _sha256(dll)
        provenance["lookahead_frames"] = json.loads(config.read_text(encoding="utf-8"))["model"]["frontend"]["lookahead"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return str(exc), provenance
    return None, provenance


class Worker(transport.Worker):
    def __init__(self, command=None, device=None):
        policy = ncd_stream.device_policy(device)
        chosen, target = (command, policy) if command else ncd_stream.choose_runtime(policy)
        options = dict(root=ROOT, script=WORKER, selection=MODEL)
        fallback_reason = None
        try:
            super().__init__(command=chosen, worker_args=("--device", target), **options)
        except (transport.WorkerError, OSError) as exc:
            if policy != "auto" or target == "cpu":
                raise
            fallback_reason = str(exc)
            chosen, target = ncd_stream.python_command(), "cpu"
            super().__init__(command=chosen, worker_args=("--device", "cpu"), **options)
        self.info.update(device_policy=policy, python=" ".join(chosen))
        if fallback_reason:
            self.info["fallback_reason"] = fallback_reason

    def decode(self, bits49):
        raise transport.WorkerError("ambe2-neurodecは連続した受信区間をまとめて復号します。")

    def decode_many(self, frames):
        """One run in order -> [(float32[160], status)]; a single request so the network sees it whole."""
        count = len(frames)
        data = b"".join(bytes(bits) for bits in frames)
        if not 0 < count <= MAX_RUN_FRAMES or len(data) != 49 * count or any(b > 1 for b in data):
            raise ValueError("INFO49は0/1の49個で、1区間は1〜%dフレームで指定してください。" % MAX_RUN_FRAMES)
        with self.lock:
            self.process.stdin.write(b"C" + struct.pack("<I", count) + data)
            self.process.stdin.flush()
            reply = self._read(count * (1 + 640))
        values = np.frombuffer(reply[count:], dtype="<f4").reshape(count, 160)
        if any(reply[:count]):
            raise transport.WorkerError("ambe2-neurodecの復号に失敗しました。" + self.stderr_tail())
        return [(values[i].copy(), reply[i]) for i in range(count)]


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
