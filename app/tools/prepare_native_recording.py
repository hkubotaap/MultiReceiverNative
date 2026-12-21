# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Prepare the native library's verified runtime manifest from bundled assets.

This is a development/distribution step. The native recording window does not
invoke Python. Re-run after deliberately updating the registered C artifacts.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "app"))

from core.analysis import koeori_c
from core.audio import native_recording
from core.ui.audio_settings import save_atomically
from vendor.ambe2 import _tables


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package-source", type=Path, help="also update the ambe_ai distribution source")
    args = parser.parse_args()
    package = ROOT / "vocoders/ambe_ai"
    folder = package / native_recording.FOLDER
    mapping = bytes(value for row in _tables.INTERLEAVE for pair in row for value in pair)
    if len(mapping) != 144 or hashlib.sha256(mapping).hexdigest() != native_recording.HASHES["interleave.bin"]:
        raise ValueError("Protocol map differs from the registered native renderer")
    paths = dict(renderer=f"vocoders/ambe_ai/{native_recording.FOLDER}/koeori_recording.exe",
                 library=f"vocoders/ambe_ai/{native_recording.FOLDER}/koeori.dll",
                 model=f"vocoders/ambe_ai/{koeori_c.FOLDER}/model.koe",
                 map=f"vocoders/ambe_ai/{native_recording.FOLDER}/interleave.bin",
                 fec="app/vendor/ambe2/_ambe2c.dll", privacy="app/core/crypto/native/t98_secret.dll")
    for name, expected in native_recording.HASHES.items():
        if name != "interleave.bin" and koeori_c.transport._sha256(folder / name) != expected:
            raise ValueError("C recording artifact differs from the registered version: " + name)
    for name, expected in koeori_c.HASHES.items():
        if koeori_c.transport._sha256(package / koeori_c.FOLDER / name) != expected:
            raise ValueError("C vocoder artifact differs from the registered version: " + name)
    hashes = {relative: hashlib.sha256((ROOT / relative).read_bytes()).hexdigest()
              for key, relative in paths.items() if key != "map"}
    hashes[paths["map"]] = hashlib.sha256(mapping).hexdigest()
    manifest = json.dumps(dict(version=1, **paths, sha256=hashes), indent=2).encode("utf-8") + b"\n"
    targets = [package]
    if args.package_source:
        targets.append(args.package_source.resolve())
    for target in targets:
        if not (target / native_recording.FOLDER).is_dir():
            raise FileNotFoundError(target / native_recording.FOLDER)
    for target in targets:
        save_atomically(target / native_recording.FOLDER / "interleave.bin", mapping)
        save_atomically(target / "koeori_native.json", manifest)
    print("Verified native recording manifest prepared")


if __name__ == "__main__":
    main()
