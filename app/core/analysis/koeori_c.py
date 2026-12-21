# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Koeori standalone C worker, using the existing receiver transport."""
import atexit
import subprocess
import tempfile
import threading

from core.analysis import neural_vocoder as transport
from core.audio.vocoder_paths import project_root as resolve_root

PACKAGE_NAME = "ambe_ai"
FOLDER = "tmp/koeori_c_v1"
HASHES = {
    "koeori.dll": "a6b1ceed477fe736f85e1ba431c214ecaa995246428070cf874e07a336c0c434",
    "koeori_worker.exe": "548cbbc75f8bd71cb3089a211d3c432d5b4730e940e6471a38cb7ee25ee27d96",
    "model.koe": "29e300a390bc1cc1d5046eb6d5d9bfaf9f4b14e2d6d1a53a55dfa0d305cfd8a9"
}
ACTIONS = transport.ACTIONS
to_pcm16 = transport.to_pcm16


def project_root():
    return resolve_root("ambe_ai", "AMBE_AI_ROOT", "ambe_ai")


def bundle_files():
    from core.audio import native_recording
    return [project_root() / FOLDER / name for name in HASHES] + native_recording.bundle_files()


def status():
    root = project_root() / FOLDER
    provenance = dict(profile="Koeori-C-v1", backend="Koeori C", device="CPU", device_type="cpu",
                      receiver_neural_inference=False, future_frames=0,
                      sample_rate=8000, samples_per_frame=160, worker_language="C")
    try:
        for name, expected in HASHES.items():
            path = root / name
            if transport._sha256(path) != expected:
                raise ValueError("Koeori C artifact hash mismatch: " + name)
        provenance["artifact_sha256"] = dict(HASHES)
    except (OSError, ValueError) as exc:
        return str(exc), provenance
    return None, provenance


class Worker(transport.Worker):
    def __init__(self):
        error, provenance = status()
        if error:
            raise transport.WorkerError(error)
        root = project_root() / FOLDER
        self.lock = threading.Lock()
        self.log = tempfile.TemporaryFile(prefix="dcr-koeori-c-")
        try:
            self.process = subprocess.Popen(
                [str(root / "koeori_worker.exe"), str(root / "model.koe")],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception:
            self.log.close()
            raise
        self.info = {**provenance, **self._hello()}


_shared = None
_shared_lock = threading.Lock()


def shared_worker():
    global _shared
    with _shared_lock:
        if _shared is None or not _shared.alive():
            _shared = Worker()
        return _shared


def close_shared():
    global _shared
    with _shared_lock:
        if _shared is not None:
            _shared.close()
            _shared = None


atexit.register(close_shared)
