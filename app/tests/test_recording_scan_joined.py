# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""DirScanCache.scan_tree without the per-folder name tuples (_joined_in) against the listing + derived path."""
import os
import random

import pytest

import recording_scan
from recording_scan import DirScanCache

pytestmark = pytest.mark.skipif(recording_scan._scan_library("scan_directory") is None,
                                reason="settings store without scan_directory")

HOUR = 3600 * 10**9


class Clock:
    def __init__(self):
        self.now = 2_000_000 * HOUR

    def __call__(self):
        return self.now


def make(root, relative, content=b"r"):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def reference_cache(clock):
    cache = DirScanCache(clock=clock)
    cache._joined_in = lambda path, ext: None          # the old path: _files_in + derived
    return cache


@pytest.mark.parametrize("seed", range(6))
def test_scan_tree_matches_the_listing_and_derived_path(tmp_path, seed):
    rng = random.Random(seed)
    root = tmp_path / "raw"
    root.mkdir()
    clock = Clock()
    new, old = DirScanCache(clock=clock), reference_cache(clock)
    days = [f"2026-11-{d:02d}" for d in range(1, 8)]
    for day in days[:4]:
        for number in range(rng.randrange(1, 25)):
            make(root, f"{day}/{day.replace('-', '')}_{number:06d}_x.t98raw", b"r" * rng.randrange(9))
    make(root, "20251001_000001_flat.t98raw")
    make(root, "misc/20251002_000001_misc.t98raw")
    previous = None
    for step in range(40):
        action = rng.randrange(7)
        day = rng.choice(days)
        if action == 0:
            make(root, f"{day}/{day.replace('-', '')}_{rng.randrange(10**6):06d}_n.t98raw")
        elif action == 1:
            files = sorted(root.rglob("*.t98raw"))
            if files:
                rng.choice(files).unlink()
        elif action == 2:
            files = sorted(root.rglob("*.t98raw"))
            if files:
                with open(rng.choice(files), "ab") as f:
                    f.write(b"grow")
        elif action == 3 and (root / day).is_dir():
            make(root, f"{day}/inner/{day.replace('-', '')}_{rng.randrange(10**6):06d}_i.t98raw")
        elif action == 4 and rng.random() < 0.3:
            new.forget()
            old.forget()
        elif action == 5:
            make(root, f"{day}/notes.txt")
        clock.now += rng.choice([0, HOUR // 2, 2 * HOUR])
        for folder in root.iterdir():
            if folder.is_dir():
                stamp = clock.now - int(rng.choice([0.1, 2, 5]) * HOUR)
                os.utime(folder, ns=(stamp, stamp))
        folders = None if rng.random() < 0.6 else {rng.choice(days)}
        got, expected = new.scan_tree(str(root), ".t98raw", folders), old.scan_tree(str(root), ".t98raw", folders)
        assert got == expected
        assert (new.scanned, new.reused) == (old.scanned, old.reused)
        previous = got
    assert new.reused > 0 and new.scanned > 0
    assert not new._dirs and new._joined and previous is not None      # no name tuples kept


def test_a_settled_folder_returns_the_same_list(tmp_path):
    root = tmp_path / "raw"
    make(root, "2026-11-01/20261101_000001_a.t98raw")
    clock = Clock()
    stamp = clock.now - 3 * HOUR
    os.utime(root / "2026-11-01", ns=(stamp, stamp))
    cache = DirScanCache(clock=clock)
    cache.scan_tree(str(root), ".t98raw")
    first = cache._joined[(str(root / "2026-11-01"), ".t98raw")][1]
    cache.scan_tree(str(root), ".t98raw")
    assert cache._joined[(str(root / "2026-11-01"), ".t98raw")][1] is first and cache.reused == 1
