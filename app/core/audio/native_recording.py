# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Typed EDU snapshot and streaming boundary for the native recording renderer.

The C process reads T98RAW, applies FEC/privacy/quality decisions, decodes Koeori,
and resamples. The library UI retains seek, volume following and tone controls.
"""
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import threading

import numpy as np

from core.analysis import koeori_c
from core.audio.vocoder_paths import DISTRIBUTION
from core.audio.recording_metadata import file_metadata_snapshot

FOLDER = "tmp/koeori_recording_c_v3"
HASHES = {
    "interleave.bin": "5a456713c8b1a7f39dcc492b29ce6cecd1c8b9cb1f6b8f29b3a538620b2358bb",
    "koeori.dll": "725eb46154cc7cf5769467f595419e9d035192ff114f7815b1b24d135d51a842",
    "koeori_recording.exe": "d3c541046e5c0c5e97a22bc0b02ba5dd870cd7af0258f10e549af3048b5fc0ff"
}


def supports(options):
    return (os.name == "nt" and options.get("playback_engine") == "koeori-c"
            and options.get("listen_preserve_audio", False)
            and not options.get("speaker_agc", True) and not options.get("ai_denoise", False))


def bundle_files():
    return [koeori_c.project_root() / FOLDER / name for name in HASHES] + [koeori_c.project_root() / "koeori_native.json"]


def metadata_snapshot(path, rows, count):
    from vendor.ambe2 import _tables
    from core.audio.voice_playback import _soft_fec
    rows = rows if rows is not None and len(rows) == count else [{} for _ in range(count)]
    mapping = bytes(value for cells in _tables.INTERLEAVE for cell in cells for value in cell)
    if len(mapping) != 144:
        raise ValueError("Invalid deinterleave mapping")
    with path.open("xb") as stream:
        stream.write(b"T98META1" + struct.pack("<I", count) + mapping)
        for row in rows:
            rich = row.get("rich") or {}
            missed, mode = row.get("missed", 0) or 0, rich.get("M", 3)
            if (isinstance(missed, bool) or not isinstance(missed, int) or not 0 <= missed <= 10000
                    or isinstance(mode, bool) or not isinstance(mode, int) or not 0 <= mode <= 7):
                raise ValueError("Invalid recorded frame metadata")
            flags = int(bool(rich.get("parityOK", True))) | (4 if row.get("recovered") else 0)
            decoded_soft = _soft_fec(row, 4)
            soft = b"".join(decoded_soft[0]) if decoded_soft else b""
            if len(soft) == 36:
                flags |= 2
            else:
                soft = bytes(36)
            stream.write(struct.pack("<IBB2x", missed, flags, mode) + soft)


class PreparedMetadata:
    """One native EDU read shared by buffer sizing, option hints and rendering."""
    def __init__(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="t98-native-metadata-")
        self.path = Path(self.temporary.name) / "metadata.bin"
        self.summary = {}

    def close(self):
        self.temporary.cleanup()


def prepare_metadata(raw_path, edu_path, frame_count):
    if not edu_path:
        return None
    prepared = PreparedMetadata()
    try:
        mapping = koeori_c.project_root() / FOLDER / "interleave.bin"
        if koeori_c.transport._sha256(mapping) != HASHES["interleave.bin"]:
            raise ValueError("Recording protocol map hash mismatch")
        if file_metadata_snapshot(prepared.path, raw_path, edu_path, frame_count, mapping, prepared.summary):
            return prepared
    except Exception:
        prepared.close()
        raise
    prepared.close()
    return None


def render_chunks(raw_path, rows, key, options, frame_count, edu_path=None, prepared_metadata=None):
    from core.crypto.secret_key import split_secret_key
    split_secret_key(key)
    if not supports(options):
        raise ValueError("Unsupported native listening options")
    error, _ = koeori_c.status()
    if error:
        raise RuntimeError(error)
    root = koeori_c.project_root()
    folder = root / FOLDER
    for name, expected in HASHES.items():
        if koeori_c.transport._sha256(folder / name) != expected:
            raise RuntimeError("Recording renderer hash mismatch: " + name)
    flags = (int(bool(options.get("soft_voice_fec", True)))
             | (2 if options.get("fill_lost_frames", True) else 0)
             | (4 if options.get("flywheel_recovery", True) else 0)
             | (8 if options.get("hq_resampler", True) else 0)
             | (16 if options.get("rich_undefined_as_voice", False) else 0))
    with tempfile.TemporaryDirectory(prefix="t98-native-recording-") as temporary:
        snapshot = prepared_metadata.path if prepared_metadata is not None else Path(temporary) / "metadata.bin"
        if prepared_metadata is None and (edu_path is None or not file_metadata_snapshot(snapshot, raw_path, edu_path, frame_count,
                                                          folder / "interleave.bin")):
            metadata_snapshot(snapshot, rows, frame_count)
        with tempfile.TemporaryFile() as log:
            process = subprocess.Popen([
                str(folder / "koeori_recording.exe"),
                str(root / koeori_c.FOLDER / "model.koe"),
                str(Path(raw_path).resolve()), str(snapshot),
                str(DISTRIBUTION / "app/vendor/ambe2/_ambe2c.dll"),
                str(DISTRIBUTION / "app/core/crypto/native/t98_secret.dll"),
                str(key), str(flags)], stdout=subprocess.PIPE, stderr=log,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

            def read(size):
                output = bytearray()
                while len(output) < size:
                    part = process.stdout.read(size - len(output))
                    if not part:
                        raise RuntimeError("Native recording renderer ended before completing its response")
                    output.extend(part)
                return bytes(output)

            def detail():
                log.seek(0)
                return log.read().decode("utf-8", "replace")[-1000:]

            try:
                timer = threading.Timer(15, process.kill)
                timer.start()
                try:
                    hello = process.stdout.readline(1024)
                finally:
                    timer.cancel()
                if not hello or not json.loads(hello).get("ready"):
                    raise RuntimeError("Native recording renderer failed to start: " + detail())
                while True:
                    timer = threading.Timer(15, process.kill)
                    timer.start()
                    try:
                        header = process.stdout.read(4)
                        if not header:
                            break
                        if len(header) != 4:
                            raise RuntimeError("Truncated native recording response")
                        count, = struct.unpack("<I", header)
                        if not 1 <= count <= 16000:
                            raise RuntimeError("Invalid native recording response size")
                        data = read(count * 14)
                    finally:
                        timer.cancel()
                    yield (np.frombuffer(data[:count * 2], "<i2").copy(),
                           np.frombuffer(data[count * 2:], "<i2").copy())
                if process.wait(5):
                    raise RuntimeError("Native recording renderer failed: " + detail())
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                process.stdout.close()
