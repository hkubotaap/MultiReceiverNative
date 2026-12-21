# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Sync must retain both native variants and rebuild for header-only changes."""
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import sys

import pytest


def sync_module():
    path = Path(__file__).resolve().parents[1] / "vendor/tools/sync_to_app.py"
    spec = importlib.util.spec_from_file_location("shelf_sync", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_unmerged_source_is_rejected_before_destination_changes(tmp_path, monkeypatch):
    sync = sync_module()
    source, app = tmp_path / "impl", tmp_path / "app"
    (source / "ambe2").mkdir(parents=True)
    (source / "ambe2/fast.py").write_text("class Decoder: pass\n")
    app.mkdir()
    monkeypatch.setattr(sync, "ROOT", source)
    monkeypatch.setattr(sys, "argv", ["sync_to_app.py", str(app)])
    with pytest.raises(SystemExit, match="Merge the phase/playback improvements"):
        sync.main()
    assert list(app.iterdir()) == []


def test_sync_copies_both_variants_and_checks_header_hash(tmp_path, monkeypatch):
    sync = sync_module()
    vendor = Path(__file__).resolve().parents[1] / "vendor"
    source, app = tmp_path / "impl", tmp_path / "app"
    (source / "ambe2").mkdir(parents=True)
    app.mkdir()
    for name in sync.PKG_FILES:
        shutil.copy2(vendor / "ambe2" / name, source / "ambe2" / name)
    for folder, names in sync.SOURCE_FILES:
        (source / folder).mkdir()
        for name in names:
            shutil.copy2(vendor / folder / name, source / folder / name)
    for name in sync.LICENSE_FILES:
        (tmp_path / name).write_text("License fixture\n")
    shutil.copy2(vendor / "HIGH_BAND_SHELF.md", source / "HIGH_BAND_SHELF.md")
    builds = []

    def build(command, check):
        assert check and command[-2:] == ["--variant", "all"]
        builds.append(command)
        hashes = {str(Path("c") / name): hashlib.sha256((source / "c" / name).read_bytes()).hexdigest()
                  for name in ("ambe2.c", "ambe2.h", "ambe2_tables.h")}
        for stem in ("_ambe2cshelf", "_ambe2phaseshelf"):
            dll = source / "ambe2" / (stem + (".dll" if sync.os.name == "nt" else ".so"))
            dll.write_bytes(b"DLL fixture")
            dll.with_suffix(".build.json").write_text(json.dumps({"sources_sha256": hashes,
                "dll_sha256": hashlib.sha256(dll.read_bytes()).hexdigest()}))

    monkeypatch.setattr(sync, "ROOT", source)
    monkeypatch.setattr(sync.subprocess, "run", build)
    monkeypatch.setattr(sys, "argv", ["sync_to_app.py", str(app)])
    monkeypatch.syspath_prepend(str(source))
    sync.main()
    assert len(builds) == 1
    sync.main()
    assert len(builds) == 1
    header = source / "c/ambe2.h"
    header.write_bytes(header.read_bytes() + b"\n/* header-only change */\n")
    sync.main()
    assert len(builds) == 2
    assert (app / "vendor/c/ambe2.h").read_bytes() == header.read_bytes()
    assert len(list((app / "vendor/ambe2").glob("*.build.json"))) == 2
    assert (app / "vendor/tools/sync_to_app.py").exists()
