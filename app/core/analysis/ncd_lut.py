# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""NCD-LUT: Japanese-focused learned tables decoded on the CPU by a native C DLL.

Two frozen builds share the same learned tables (v2 selection):
- v2: C waveform synthesis, NumPy table lookup/prediction (ABI 1 DLL). The
  current ambe_ai runtime only accepts ABI 2, so v2 loads the runtime that was
  saved together with its DLL.
- v3: the whole INFO49 -> PCM frame in C (ABI 2 DLL, ``ncd_lut_v3``).

Tables and implementation stay in ambe_ai. Availability checks only read files;
the isolated worker uses the shared INFO49/PCM comparison protocol.
"""
import atexit
from dataclasses import dataclass
import json
import os
from pathlib import Path
import sys
import threading

from core.analysis import neural_vocoder as transport

ACTIONS = transport.ACTIONS
to_pcm16 = transport.to_pcm16
SELECTION = "tmp/ncd_lut_japanese_final_v2_20261109/frozen_selection.json"
NATIVE_LIBRARY = "tmp/ncd_lut_cpu_packed_speed_20261109/ncd_lut_cpu.dll"
NATIVE_LIBRARY_SHA256 = "ae48dd17754eb4690ff10849747c61c2c50956f56fc33553bca9f1ddabb0f641"
# Python runtime saved with the v2 DLL (ABI 1); the live research runtime is ABI 2.
RUNTIME_DIR = "tmp/ncd_lut_cpu_packed_speed_20261109/source_snapshot"
RESEARCH_DIR = "research/table_free_decoder"
WORKER = Path(__file__).with_name("ncd_lut_worker.py")
SOURCES = ("ar_codebook_runtime.py", "harmonic_codebook_synth.py", "coherent_synth.py",
           "synth.py", "features.py", "native_codebook_runtime.py", "native/ncd_lut_cpu.c")
RUNTIME_SOURCES = ("native_codebook_runtime.py", "ar_codebook_runtime.py")
PACKAGE_NAME = 'ambe_ai'


def bundle_files(profile=None):
    profile = profile or v2_profile()
    root = project_root()
    _, _, tables = read_selection(root, selection_path(), profile)
    runtime = read_runtime(root, profile)
    return [selection_path(), selection_path().with_name('protocol.json'), tables,
            read_native_library(root, profile=profile), *runtime.glob('*.py')]


@dataclass(frozen=True)
class Profile:
    id: str                     # recorded in provenance, e.g. "NCD-LUT-v2"
    title: str                  # shown in messages, e.g. "NCD-LUT v2"
    native_library: str         # relative to the ambe_ai root
    native_library_sha256: str
    library_env: str            # environment variable overriding the DLL
    runtime_dir: str            # folder of native_codebook_runtime.py for this DLL ABI


def v2_profile():
    # Built on each call so tests and overrides of the module constants apply.
    return Profile("NCD-LUT-v2", "NCD-LUT v2", NATIVE_LIBRARY, NATIVE_LIBRARY_SHA256,
                   "NCD_LUT_NATIVE_LIBRARY", RUNTIME_DIR)


def project_root():
    return transport.project_root()


def selection_path():
    return project_root() / (os.environ.get("AMBE_AI_NCD_LUT_SELECTION") or SELECTION)


def python_command():
    chosen = os.environ.get("DCR_NCD_LUT_PYTHON")
    bundled = transport.DISTRIBUTION / "python/python.exe"
    return [chosen or (str(bundled) if bundled.is_file() else sys.executable)]


def native_library_path(root=None, profile=None):
    profile = profile or v2_profile()
    return Path(root or project_root()) / (os.environ.get(profile.library_env) or profile.native_library)


def runtime_path(root=None, profile=None):
    return Path(root or project_root()) / (profile or v2_profile()).runtime_dir


def read_native_library(root, path=None, profile=None):
    profile = profile or v2_profile()
    library = Path(path) if path is not None else native_library_path(root, profile)
    if not library.is_file():
        raise FileNotFoundError(f"{profile.title}のC版DLLがありません: {library}")
    if (library.resolve() == (Path(root) / profile.native_library).resolve()
            and transport._sha256(library) != profile.native_library_sha256):
        raise ValueError(f"{profile.title}のC版DLLのハッシュが検証済み版と一致しません。")
    return library


def read_runtime(root, profile=None):
    profile = profile or v2_profile()
    folder = runtime_path(root, profile)
    for name in RUNTIME_SOURCES:
        if not (folder / name).is_file():
            raise FileNotFoundError(f"{profile.title}のPython実行部がありません: {folder / name}")
    return folder


def read_selection(root, path, profile=None):
    title = (profile or v2_profile()).title
    root, path = Path(root), Path(path)
    frozen = json.loads(path.read_text(encoding="utf-8"))
    # v2 records inference constraints in the adjacent protocol, rather than
    # the selection JSON. Keep inline constraints supported for custom tables.
    constraints = frozen
    if "receiver_neural_inference" not in frozen:
        constraints = json.loads(path.with_name("protocol.json").read_text(encoding="utf-8"))
        if constraints.get("receiver_gpu") is not False or constraints.get("future_frames") != 0:
            raise ValueError(f"{title}にはCPU・未来フレーム不使用の固定済み構成が必要です。")
    if constraints.get("receiver_neural_inference") is not False:
        raise ValueError(f"{title}には受信時ニューラル推論なしの固定済み構成が必要です。")
    selected = frozen["selected"]
    tables = root / selected["checkpoint"]
    if not tables.is_file():
        raise FileNotFoundError(f"{title}の学習表がありません: {tables}")
    if transport._sha256(tables) != selected["checkpoint_sha256"]:
        raise ValueError(f"{title}の学習表のハッシュが固定済み構成と一致しません。")
    for name in SOURCES:
        if not (root / RESEARCH_DIR / name).is_file():
            raise FileNotFoundError(f"{title}の実装がありません: {name}")
    return frozen, selected, tables


def status():
    return profile_status(v2_profile())


def profile_status(profile):
    root = project_root()
    provenance = {"profile": profile.id, "ambe_ai_root": str(root),
                  "backend": "NativeARCodebookDecoder", "device_type": "cpu",
                  "receiver_neural_inference": False, "future_frames": 0,
                  "sample_rate": 8000, "samples_per_frame": 160}
    try:
        path = selection_path()
        frozen, selected, tables = read_selection(root, path, profile)
        library = read_native_library(root, profile=profile)
        runtime = read_runtime(root, profile)
        provenance.update(selection=str(path), selection_sha256=transport._sha256(path),
                          selected=selected["label"], tables=str(tables),
                          tables_sha256=transport._sha256(tables),
                          native_library=str(library), native_library_sha256=transport._sha256(library),
                          runtime=str(runtime),
                          runtime_sha256={name: transport._sha256(runtime / name) for name in RUNTIME_SOURCES},
                          alignment_samples=frozen.get("alignment_samples"),
                          selection_language=frozen.get("selection_language"),
                          settings_baked_into_tables={name: selected[name] for name in
                              ("voice_scale", "gain", "gain_db", "threshold", "temporal_emphasis",
                               "global_scale", "context_strength", "cold_start") if name in selected},
                          source_sha256={name: transport._sha256(root / RESEARCH_DIR / name)
                                         for name in SOURCES}, python=" ".join(python_command()))
        if "receiver_neural_inference" not in frozen:
            protocol = path.with_name("protocol.json")
            provenance.update(protocol=str(protocol), protocol_sha256=transport._sha256(protocol))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return str(exc), provenance
    return None, provenance


class ProfileWorker(transport.Worker):
    def __init__(self, profile, command=None, root=None, script=None, selection=None, library=None):
        chosen = command or python_command()
        super().__init__(command=chosen, root=root or project_root(), script=script or WORKER,
                         selection=selection or selection_path(),
                         worker_args=("--native-library", str(library or native_library_path(root, profile)),
                                      "--runtime-dir", str(runtime_path(root, profile)),
                                      "--profile", profile.id, "--title", profile.title,
                                      "--library-sha256", profile.native_library_sha256,
                                      "--default-library", profile.native_library))
        self.info["python"] = " ".join(chosen)


class Worker(ProfileWorker):
    def __init__(self, command=None, root=None, script=None, selection=None, library=None):
        super().__init__(v2_profile(), command, root, script, selection, library)


class SharedWorker:
    """One lazily started worker per profile, closed at exit."""

    def __init__(self, factory):
        self.factory, self.worker, self.lock = factory, None, threading.Lock()
        atexit.register(self.close)

    def get(self):
        with self.lock:
            if self.worker is None or not self.worker.alive():
                self.worker = self.factory()
            return self.worker

    def close(self):
        with self.lock:
            if self.worker is not None:
                self.worker.close()
                self.worker = None


_shared = SharedWorker(lambda: Worker())


def shared_worker():
    return _shared.get()


def close_shared():
    _shared.close()
