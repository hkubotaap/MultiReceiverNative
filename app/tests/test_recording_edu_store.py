# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""RecordingIndex's EDU location map held in C (edu_store_py.c) against the Python map it replaces.

The same folder trees and operations go to an index whose day function is recording_scan.day_folder (the C
tables) and to one whose day function is an equal wrapper (the Python dicts): every edu_file answer, the merged
_edu_parts, _edu_complete and the DirScanCache counters must agree after every step.
"""
import os
import random

import pytest

import recording_index as module
from recording_scan import DirScanCache, day_folder

pytestmark = pytest.mark.skipif(module._edu_store_library() is None, reason="settings store without edu_store")

HOUR = 3600 * 10**9


def python_day(base):
    return day_folder(base)


class Clock:
    def __init__(self):
        self.now = 0

    def __call__(self):
        return self.now


def make(root, relative, content):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def settle(folder, clock, hours):
    """Date the folder `hours` before the clock (its stamp is what the caches compare)."""
    stamp = clock.now - int(hours * HOUR)
    os.utime(folder, ns=(stamp, stamp))


def check(native, reference, bases, native_cache, reference_cache):
    assert native._edu_complete == reference._edu_complete
    assert native.edu_scanned == reference.edu_scanned
    if reference._edu_parts is not None:
        assert native._edu_parts == reference._edu_parts
    for base in bases:
        assert native.edu_file(base) == reference.edu_file(base), base
    if native_cache is not None:
        assert (native_cache.scanned, native_cache.reused) == (reference_cache.scanned, reference_cache.reused)


@pytest.mark.parametrize("seed", range(5))
@pytest.mark.parametrize("cached", [True, False])
def test_c_tables_match_the_python_map(tmp_path, seed, cached):
    rng = random.Random(seed)
    root = tmp_path / "edu"
    root.mkdir()
    clock = Clock()
    clock.now = 2_000_000 * HOUR
    native = module.RecordingIndex(str(tmp_path / "native.json"))
    reference = module.RecordingIndex(str(tmp_path / "reference.json"))
    native_cache = DirScanCache(clock=clock) if cached else None
    reference_cache = DirScanCache(clock=clock) if cached else None
    days = [f"202611{d:02d}" for d in range(1, 9)]
    bases = set()

    def add(day, number, where=None):
        base = f"{day}_{number:06d}_" + rng.choice(["call", "受信", "x" * 40, "ch12_351"])
        folder = where if where is not None else f"{day[:4]}-{day[4:6]}-{day[6:]}"
        make(root, f"{folder}/{base}.jsonl" if folder else f"{base}.jsonl", b"e" * rng.randrange(50))
        bases.add(base)
        return base

    for day in days[:5]:
        for number in range(rng.randrange(1, 30)):
            add(day, number)
    add(days[0], 900, where="")                                   # the old flat layout
    add(days[1], 901, where=f"{days[2][:4]}-{days[2][4:6]}-{days[2][6:]}")   # a file in the wrong day
    (root / "unrelated").mkdir()
    for step in range(40):
        action = rng.randrange(8)
        if action == 0:
            add(rng.choice(days), rng.randrange(1000, 2000))
        elif action == 1 and bases:
            base = rng.choice(sorted(bases))
            for path in root.rglob(base + ".jsonl"):
                path.unlink()
        elif action == 2:
            target = rng.choice(list(root.rglob("*.jsonl")) or [None])
            if target is not None:
                with open(target, "ab") as f:
                    f.write(b"grow")
        elif action == 3:
            folder = root / f"2026-11-0{rng.randrange(1, 9)}"
            if folder.is_dir():
                (folder / "sub").mkdir(exist_ok=True)
        elif action == 4 and native_cache is not None and rng.random() < 0.3:
            native_cache.forget()
            reference_cache.forget()
        clock.now += rng.choice([0, HOUR // 2, 2 * HOUR])
        for folder in root.iterdir():
            if folder.is_dir():
                settle(folder, clock, rng.choice([0.1, 2, 5]))
        folders = None if rng.random() < 0.5 else {f"2026-11-0{rng.randrange(1, 9)}" for _ in range(2)}
        native.scan_edu(str(root), day_folder, folders, native_cache)
        reference.scan_edu(str(root), python_day, folders, reference_cache)
        check(native, reference, sorted(bases) + ["20261109_000000_none", "short"], native_cache, reference_cache)
    if cached:
        assert native_cache.reused > 0 and native_cache.scanned > 0       # both paths of the cache were taken
    assert native._edu_store is not None and reference._edu_store is None
    assert module._edu_store_library().edu_store_days(native._edu_store)          # the C tables were used


def test_a_reused_day_keeps_its_table_and_view(tmp_path):
    root = tmp_path / "edu"
    clock = Clock()
    clock.now = 2_000_000 * HOUR
    base = "20261103_000001_call"
    make(root, f"2026-11-03/{base}.jsonl", b"x")
    settle(root / "2026-11-03", clock, 3)
    cache = DirScanCache(clock=clock)
    index = module.RecordingIndex(str(tmp_path / "index.json"))
    index.scan_edu(str(root), day_folder, None, cache)
    view = index._edu_parts["2026-11-03"]
    assert isinstance(view, module._EduDayView) and view[base][1:] == (1, view[base][2])
    index.scan_edu(str(root), day_folder, None, cache)
    assert cache.reused == 1 and index._edu_parts["2026-11-03"] is view
    assert index.edu_file(base)[0] == str(root / "2026-11-03" / (base + ".jsonl"))


def test_the_store_is_much_smaller_than_the_dicts(tmp_path):
    root = tmp_path / "edu"
    for number in range(3000):
        make(root, f"2026-11-03/20261103_{number:06d}_ch12_351.256250MHz_abcdef.jsonl", b"")
    index = module.RecordingIndex(str(tmp_path / "index.json"))
    index.scan_edu(str(root), day_folder)
    library = module._edu_store_library()
    assert library.edu_store_memory(index._edu_store) < 3000 * 150
    assert len(index._edu_parts["2026-11-03"]) == 3000
