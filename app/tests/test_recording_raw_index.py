# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""RecordingIndex's RAW inventory held in C (raw_index_py.c) against the {base: path} dict it replaces."""
import random

import pytest

import recording_index as module
from core import native_settings

library = native_settings.library()
pytestmark = pytest.mark.skipif(library is None or not hasattr(library, "raw_index_new"),
                                reason="settings store without raw_index")


def reference_inventory(previous, files, days):
    """set_raw_files' original dict logic."""
    inventory = {module._base_of(path): path for path in files}
    if days is None:
        return inventory
    if previous is None:
        return None
    merged = dict(previous)
    for base in [b for b in merged if b[:8] in days]:
        del merged[base]
    merged.update(inventory)
    return merged


def random_path(rng):
    day = f"202611{rng.randrange(1, 6):02d}"
    name = rng.choice([f"{day}_{rng.randrange(40):06d}_call.t98raw", f"{day}_{rng.randrange(40):06d}",
                       f".{day}hidden", f"{day}_{rng.randrange(40):02d}_受信.t98raw", f"{day}.a.b.t98raw",
                       f"{day}_x.", "noday.t98raw"])
    folder = rng.choice(["D:\\data\\raw\\2026-11-01", "D:/data/raw", "", "C:\\x.y\\z"])
    return f"{folder}{rng.choice(['\\', '/'])}{name}" if folder else name


@pytest.mark.parametrize("seed", range(8))
def test_inventory_matches_the_dict(tmp_path, seed):
    rng = random.Random(seed)
    index = module.RecordingIndex(str(tmp_path / "index.json"))
    expected = None
    for step in range(60):
        files = [random_path(rng) for _ in range(rng.randrange(0, 80))]
        days = None if rng.random() < 0.4 else {f"202611{rng.randrange(1, 6):02d}" for _ in range(rng.randrange(1, 3))}
        index.set_raw_files(files, days=days)
        expected = reference_inventory(expected, files, days)
        got = index._raw_files
        if expected is None:
            assert got is None
            continue
        assert isinstance(got, module._RawFilesView)
        assert list(got) == list(expected)                       # the dict's order
        assert dict(got.items()) == expected
        for base in list(expected)[:20] + ["missing", "", "\udc80"]:
            assert got.get(base) == expected.get(base) and (base in got) == (base in expected)


def test_a_lone_surrogate_path_keeps_the_dict(tmp_path):
    index = module.RecordingIndex(str(tmp_path / "index.json"))
    files = ["D:\\raw\\20261101_000001_a.t98raw", "D:\\raw\\20261101_\udc80.t98raw"]
    index.set_raw_files(files)
    assert type(index._raw_files) is dict and index._raw_files == reference_inventory(None, files, None)
    index.set_raw_files(["D:\\raw\\20261102_000001_b.t98raw"], days={"20261102"})
    assert type(index._raw_files) is dict and len(index._raw_files) == 3


@pytest.mark.parametrize("seed", range(4))
def test_pool_map_is_the_same_with_the_c_inventory(tmp_path, seed):
    rng = random.Random(seed)
    index = module.RecordingIndex(str(tmp_path / "index.json"))
    if index._maps is None:
        pytest.skip("no C maps")
    files = []
    for number in range(300):
        base = f"202611{rng.randrange(1, 4):02d}_{number:06d}_c"
        index.put_header(base, (1, 2), (rng.choice([351_250_000, 351_256_250]), "123", rng.random() < 0.7))
        summary = dict.fromkeys(module.EDU_FIELDS, 0)
        summary.update(uc=rng.choice([1, 2, 511, None, "x"]), crc_pct=None)
        index.put_edu(base, (3, 4), summary)
        if rng.random() < 0.8:
            files.append(f"D:\\raw\\{base[:4]}-{base[4:6]}-{base[6:8]}\\{base}.t98raw")
    index.set_raw_files(files)
    view = index._raw_files
    assert isinstance(view, module._RawFilesView)
    with_c = index._library.maps_pool(index._maps, view.index)
    with_dict = index._library.maps_pool(index._maps, dict(view.items()))
    assert with_c == with_dict and with_c
    for (frequency, uc) in with_c:
        assert index.pool_candidates(frequency, uc)
