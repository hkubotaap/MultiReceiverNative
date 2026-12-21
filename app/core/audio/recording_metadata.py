# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""ABI 1 bridge to the EDU metadata reader; no synthesis or UI dependencies.

The native declaration is native_ui/src/recording_metadata_api.h. SHA-pinned,
side-by-side DLLs remain loaded for the process lifetime; metadata file ownership
belongs to the caller. Missing adapters return False, invalid adapters raise.
"""
import ctypes as ct
from functools import lru_cache
import hashlib
import json
from pathlib import Path

@lru_cache(maxsize=4)
def _metadata_library(name, expected):
    if Path(name).name != name or Path(name).suffix.lower() != ".dll":
        raise ValueError("Invalid native recording metadata filename")
    path = Path(__file__).with_name("native") / name
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError("Native recording metadata hash mismatch")
    library = ct.CDLL(str(path))
    library.recording_metadata_abi.restype = ct.c_uint
    if library.recording_metadata_abi() != 1:
        raise ValueError("Unsupported recording metadata ABI")
    library.recording_metadata_write.argtypes = [ct.c_wchar_p] * 4 + [ct.POINTER(ct.c_uint),
        ct.POINTER(ct.c_uint64), ct.POINTER(ct.c_uint), ct.c_void_p, ct.c_uint]
    library.recording_metadata_write.restype = ct.c_int
    return library


def file_metadata_snapshot(output, raw_path, edu_path, frame_count, mapping, summary=None):
    """Read EDU and serialize quality in native code, preserving the UI's path lookup.

    Missing optional adapter returns False for older distributions. Installed but
    invalid adapters fail visibly rather than silently changing the playback path.
    """
    folder = Path(__file__).with_name("native")
    manifest_path = folder / "recording_metadata.json"
    if not manifest_path.is_file():
        return False
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("version") != 1:
        raise ValueError("Invalid native recording metadata manifest")
    library = _metadata_library(manifest["library"], manifest["sha256"])
    count, bound, available, error = ct.c_uint(), ct.c_uint64(), ct.c_uint(), ct.create_string_buffer(1024)
    result = library.recording_metadata_write(str(Path(raw_path).resolve()), str(Path(edu_path).resolve()),
                                              str(mapping), str(output), ct.byref(count), ct.byref(bound),
                                              ct.byref(available), error, len(error))
    if result:
        raise RuntimeError("Native recording metadata failed: " + error.value.decode("utf-8", "replace"))
    if count.value != frame_count:
        raise ValueError("Recording changed while preparing playback")
    if summary is not None:
        summary.update(max_frames=bound.value, available=dict(soft_voice_fec=bool(available.value & 1),
                       flywheel_recovery=bool(available.value & 2), pitch_plc=bool(available.value & 4)))
    return True
